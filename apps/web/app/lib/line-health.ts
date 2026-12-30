import type { Line } from "./library";
import type { Hls } from "@videojs/hlsjs-video";

const cooldown = 5 * 60_000;
const fallback = new Map<string, number>();
const preferredKey = "ianime:last-playing-host";
let preferredHost = "";
// 这些主机在部分网络下拒绝播放或无法加载。仅对精确主机降权，用户本机的播放结果优先。
const backupHosts = new Set([
  "svip.jijiplay14.com", "ukzyvod3.ukubf5.com", "play.hhuus.com", "1080p.huyall.com",
  "svip.jijiplay18.com", "v.gsuus.com",
]);
const initialErrors = new Set([
  "manifestLoadError", "manifestLoadTimeOut", "manifestParsingError", "manifestIncompatibleCodecsError",
  "levelLoadError", "levelLoadTimeOut", "levelParsingError", "levelEmptyError",
]);

// 有备线时仍快速切走。手选和最后一次机会允许冷清单及首个分片各自完成。
export function hlsBudgets(manual: boolean, another: boolean) {
  return manual || !another
    ? {firstByte: 22000, manifest: 24000, startup: 34000, stall: 18000}
    : {firstByte: 4500, manifest: 6000, startup: 8000, stall: 9000};
}

// 只有这组茅台主机在整片传输期间持续回小块数据。保留手选、无备线和双 HLS 的既有策略。
export function watchDelivery(line: Line, manual: boolean, another: boolean, embedded: boolean) {
  return !manual && !another && embedded && !line.alternateCut && line.quality === "HLS" &&
    hostFor(line) === "vodcnd14.sbjxc.com";
}

export type FragmentTransfer = {
  loaded: number; total: number; aborted: boolean;
  loading: {start: number; first: number; end: number};
};

// 只在播放头确实停住时估计本片剩余时间。清单耗时不算入片速，刚拖动也重新等待。
export function slowFragment(wait: number, now: number, stats?: FragmentTransfer) {
  if (wait < 8000) return false;
  if (!stats || stats.aborted) return wait >= 12000;
  const {loaded, total, loading} = stats;
  if (loading.end > 0 || !loading.start) return false;
  const age = now - loading.start;
  if (!loaded) return age >= 8000 || wait >= 15000;
  if (loading.first < loading.start || total <= loaded) return false;
  const elapsed = now - loading.first;
  return elapsed >= 5000 && (total - loaded) * elapsed > loaded * 14000;
}

const playbackLoads = new Set(["manifestLoadError", "levelLoadError", "fragLoadError", "keyLoadError", "audioTrackLoadError"]);
type LoadError = {
  response?: {code?: number} | null;
  networkDetails?: unknown;
  frag?: {type?: string} | null;
};
type LoadPolicy = typeof Hls.DefaultConfig.fragLoadPolicy;

export function manifestPolicy(budget: ReturnType<typeof hlsBudgets>): LoadPolicy {
  // 手选或只剩一条直连，首次超时后仍有约 10 秒可以重连。总起播时限不重新计时。
  // 有快速备线时直接换线，任何 HTTP 错误都不在原清单上重试。
  return {default: {
    maxTimeToFirstByteMs: budget.firstByte, maxLoadTimeMs: budget.manifest,
    timeoutRetry: budget.startup - budget.manifest >= 10000
      ? {maxNumRetry: 1, retryDelayMs: 250, maxRetryDelayMs: 250}
      : null,
    errorRetry: null,
  }};
}

// 不修改 Hls 全局默认值，也不改变其他网络错误的恢复策略。
export function withoutForbiddenRetry(policy: LoadPolicy): LoadPolicy {
  const retry = policy.default.errorRetry;
  if (!retry) return policy;
  return {...policy, default: {...policy.default, errorRetry: {
    ...retry,
    shouldRetry(config, count, timedOut, response, suggested) {
      if (response?.code === 403) return false;
      return retry.shouldRetry?.(config, count, timedOut, response, suggested) ?? suggested;
    },
  }}};
}

export function switchOnError(fatal: boolean, details: string, ready: boolean, data?: LoadError) {
  if (fatal || (!ready && initialErrors.has(details))) return true;
  if (!playbackLoads.has(details) || data?.frag?.type === "subtitle") return false;
  // 只认浏览器实际暴露的拒绝状态。跨域时的状态 0 也可能是暂时断网。
  const transport = data?.networkDetails;
  return data?.response?.code === 403 || (typeof transport === "object" && transport !== null &&
    "status" in transport && transport.status === 403);
}

function hostFor(line: Line) {
  // 同文件镜像由字节流服务自行切换。浏览器只记直连主机，不存路径或签名。
  if (line.asset_key || line.quality === "EMBED") return;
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
  if (line.alternateCut) return;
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
    if (tried.has(i) || line.alternateCut) continue;
    const host = hostFor(line);
    // 跨站播放器需要点播，不能继承站内进度。所有可续播线路都失败后才切过去。
    let rank = line.quality === "EMBED" ? 5 : 1;
    if (host) {
      const key = "ianime:failed-host:" + host;
      let until = fallback.get(key) ?? 0;
      try { until = Number(sessionStorage.getItem(key)) || until; } catch { /* 使用内存记录。 */ }
      if (until > Date.now()) rank = backupHosts.has(host) ? 4 : 3;
      // 其他集记住的上游不能抢在整话索引前面。冷却、失败重试和手动选线仍然生效。
      else if (i === 0 && line.verifiedProgram) return i;
      else if (last === host) return i;
      else if (backupHosts.has(host)) rank = 2;
    }
    if (rank < bestRank) {
      bestRank = rank;
      best = i;
    }
  }
  // 没有更好的选择时，仍给暂时降权的线路一次机会。
  return best;
}
