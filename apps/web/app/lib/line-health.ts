import type { Line } from "./library";

const cooldown = 5 * 60_000;
const fallback = new Map<string, number>();
const initialErrors = new Set([
  "manifestLoadError", "manifestLoadTimeOut", "manifestParsingError", "manifestIncompatibleCodecsError",
  "levelLoadError", "levelLoadTimeOut", "levelParsingError", "levelEmptyError",
]);

export function switchOnError(fatal: boolean, details: string, ready: boolean) {
  return fatal || (!ready && initialErrors.has(details));
}

function keyFor(line: Line) {
  // 同文件镜像由字节流服务自行切换。浏览器只记直连主机，不存路径或签名。
  if (line.asset_key) return;
  try {
    const url = new URL(line.manifest);
    if (url.protocol === "https:") return "ianime:failed-host:" + url.hostname;
  } catch { /* 站内相对地址不参与主机降权。 */ }
}

export function recordLine(line: Line, failed: boolean) {
  const key = keyFor(line);
  if (!key) return;
  const until = failed ? Date.now() + cooldown : 0;
  if (failed) fallback.set(key, until);
  else fallback.delete(key);
  try {
    if (failed) sessionStorage.setItem(key, String(until));
    else sessionStorage.removeItem(key);
  } catch { /* 存储被禁用时仍能在本页切集。 */ }
}

export function nextLine(lines: Line[], tried: ReadonlySet<number> = new Set()) {
  let lastResort = -1;
  for (const [i, line] of lines.entries()) {
    if (tried.has(i)) continue;
    if (lastResort === -1) lastResort = i;
    const key = keyFor(line);
    if (!key) return i;
    let until = fallback.get(key) ?? 0;
    try { until = Number(sessionStorage.getItem(key)) || until; } catch { /* 使用内存记录。 */ }
    if (until <= Date.now()) return i;
  }
  // 没有更好的选择时，仍给暂时降权的线路一次机会。
  return lastResort;
}
