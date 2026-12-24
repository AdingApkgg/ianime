import type { Line } from "./library";

const cooldown = 5 * 60_000;
const fallback = new Map<string, number>();
const preferredKey = "ianime:last-playing-host";
let preferredHost = "";
// 该主机在部分网络下拒绝清单请求。只影响自动起播次序，用户本机的播放结果优先。
const backupHost = "svip.jijiplay14.com";
const initialErrors = new Set([
  "manifestLoadError", "manifestLoadTimeOut", "manifestParsingError", "manifestIncompatibleCodecsError",
  "levelLoadError", "levelLoadTimeOut", "levelParsingError", "levelEmptyError",
]);

export function switchOnError(fatal: boolean, details: string, ready: boolean) {
  return fatal || (!ready && initialErrors.has(details));
}

function hostFor(line: Line) {
  // 同文件镜像由字节流服务自行切换。浏览器只记直连主机，不存路径或签名。
  if (line.asset_key) return;
  try {
    const url = new URL(line.manifest);
    if (url.protocol === "https:") return url.hostname;
  } catch { /* 站内相对地址不参与主机降权。 */ }
}

function preferred() {
  try { return sessionStorage.getItem(preferredKey) || preferredHost; }
  catch { return preferredHost; }
}

export function recordLine(line: Line, failed: boolean) {
  const host = hostFor(line);
  if (!host) return;
  const key = "ianime:failed-host:" + host;
  const changePreference = !failed || preferred() === host;
  if (changePreference) preferredHost = failed ? "" : host;
  const until = failed ? Date.now() + cooldown : 0;
  if (failed) fallback.set(key, until);
  else fallback.delete(key);
  try {
    if (failed) sessionStorage.setItem(key, String(until));
    else sessionStorage.removeItem(key);
    if (changePreference) {
      if (failed) sessionStorage.removeItem(preferredKey);
      else sessionStorage.setItem(preferredKey, host);
    }
  } catch { /* 存储被禁用时仍能在本页切集。 */ }
}

export function nextLine(lines: Line[], tried: ReadonlySet<number> = new Set()) {
  const last = preferred();
  let best = -1;
  let bestRank = Infinity;
  for (const [i, line] of lines.entries()) {
    if (tried.has(i)) continue;
    const host = hostFor(line);
    let rank = 1;
    if (host) {
      const key = "ianime:failed-host:" + host;
      let until = fallback.get(key) ?? 0;
      try { until = Number(sessionStorage.getItem(key)) || until; } catch { /* 使用内存记录。 */ }
      if (until > Date.now()) rank = host === backupHost ? 4 : 3;
      else if (last === host) return i;
      else if (host === backupHost) rank = 2;
    }
    if (rank < bestRank) {
      bestRank = rank;
      best = i;
    }
  }
  // 没有更好的选择时，仍给暂时降权的线路一次机会。
  return best;
}
