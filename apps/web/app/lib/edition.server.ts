import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import type { Episode, Line } from "./library";
import type { LineTiming } from "./program-time";

export const editionPath = /^\/media\/editions\/[a-f0-9]{64}\.m3u8$/;
const sha = (value: string) => createHash("sha256").update(value).digest("hex");

type Program = {manifest: string; baseline: number; seconds: number};
type Programs = Map<string, Program>;

// 一次读取随发布生成的清单。既不按站内域名推测集号，也不在每次打开选集页时逐话请求线路。
export function readPrograms(raw: unknown, read: (path: string) => string): Programs {
  const result: Programs = new Map();
  if (!Array.isArray(raw)) return result;
  const seen = new Set<string>();
  for (const row of raw) {
    const {slug, key, checksum, baseline, ms, parts} = row ?? {};
    if (typeof slug !== "string" || !/^bgm-[1-9]\d*$/.test(slug) ||
        typeof key !== "string" || !/^[1-9]\d*$/.test(key) ||
        typeof checksum !== "string" || !/^[a-f0-9]{64}$/.test(checksum) ||
        !Number.isSafeInteger(baseline) || baseline < 1 || !Number.isSafeInteger(ms) ||
        ms <= 0 || ms > 86_400_000 || !Number.isInteger(parts) || parts < 2 || parts > 5) continue;
    const id = slug + "/" + key;
    if (seen.has(id)) { result.delete(id); continue; }
    seen.add(id);
    const path = "/media/editions/" + checksum + ".m3u8";
    let body: string;
    try { body = read("./build/client" + path); } catch { continue; }
    if (sha(body) !== checksum || !body.startsWith("#EXTM3U\n") || !body.endsWith("#EXT-X-ENDLIST\n") ||
        body.split("\n#EXT-X-DISCONTINUITY\n").length !== parts) continue;
    let total = 0;
    for (const match of body.matchAll(/^#EXTINF:(\d+(?:\.\d+)?),$/gm)) total += Number(match[1]);
    if (Math.abs(Math.round(total * 1000) - ms) > parts / 2) continue;
    result.set(id, {manifest: "https://anime.saop.cc" + path, baseline, seconds: Math.round(ms / 1000)});
  }
  return result;
}

function configuredPrograms(): Programs {
  const file = "./editionPrograms.json";
  if (!existsSync(file)) return new Map();
  try {
    return readPrograms(JSON.parse(readFileSync(file, "utf8")), path => readFileSync(path, "utf8"));
  } catch {
    console.warn("节目时长索引不可读，沿用原分集目录");
    return new Map();
  }
}
const programs = configuredPrograms();

// 入口和章节任一变化都不能沿用旧时差。只把选中话用到的数值交给播放器。
function readTiming(parts: unknown, cuts: unknown, extraMs?: unknown): LineTiming | undefined {
  if (!Array.isArray(parts) || !parts.length || parts.length > 20000 ||
      !Array.isArray(cuts) || !cuts.length || cuts.length > 128) return;
  if (extraMs !== undefined && (typeof extraMs !== "number" || !Number.isSafeInteger(extraMs) ||
      extraMs <= 0 || extraMs > 60000)) return;
  let end = 0, cc = 0;
  for (const part of parts) {
    if (!Array.isArray(part) || part.length !== 3 || !part.every(Number.isSafeInteger)) return;
    const [start, duration, counter] = part;
    if (start < 0 || (end === 0 ? start !== 0 : Math.abs(start - end) > 1) ||
        duration <= 0 || start + duration > 86400000 || counter < cc || counter > cc + 1) return;
    end = start + duration;
    cc = counter;
  }
  const edits = [];
  let next = 0, length = end;
  for (const cut of cuts) {
    if (!Array.isArray(cut) || cut.length !== 2 || !cut.every(Number.isSafeInteger)) return;
    const [at, ms] = cut;
    if (at < next || at >= end || ms === 0 || Math.abs(ms) >= end || at + ms > end) return;
    next = at + Math.max(1, ms);
    length -= ms;
    edits.push({start: at / 1000, length: ms / 1000});
  }
  if (length > 0 && length <= 86400000) return extraMs === undefined ? {parts, edits} : {parts, edits, extraMs};
}

export function readLineTimings(raw: unknown) {
  const times = new Map<string, LineTiming>();
  if (!Array.isArray(raw)) return times;
  const seen = new Set<string>();
  for (const row of raw) {
    const {slug, key, entry, parts, cuts} = row ?? {};
    if (typeof slug !== "string" || !/^bgm-[1-9]\d*$/.test(slug) ||
        typeof key !== "string" || !/^[1-9]\d*$/.test(key) ||
        typeof entry !== "string" || !/^[a-f0-9]{64}$/.test(entry)) continue;
    const id = slug + "/" + key + "/" + entry;
    if (seen.has(id)) { times.delete(id); continue; }
    seen.add(id);
    const timing = readTiming(parts, cuts, row.extraMs);
    if (timing) times.set(id, timing);
  }
  return times;
}

function configuredTimings() {
  const file = "./lineTimings.json";
  if (existsSync(file)) {
    try { return readLineTimings(JSON.parse(readFileSync(file, "utf8"))); }
    catch { console.warn("线路时间表不可读，沿用原版进度"); }
  }
  return new Map<string, LineTiming>();
}
const timings = configuredTimings();

// 同一节目可能同时发行两篇版和三篇合辑。只在本话有已核对的整话时分开处理，
// 不能从来源名称、列表位置或时长判断另一条是不是合辑。
export function readAlternateCuts(raw: unknown) {
  const cuts = new Map<string, {programs: Set<string>; alternates: Set<string>}>();
  if (!Array.isArray(raw)) return cuts;
  const seen = new Set<string>();
  const valid = (v: unknown): v is string[] => Array.isArray(v) && v.length > 0 && v.length <= 32
    && v.every(s => typeof s === "string" && /^[a-f0-9]{64}$/.test(s));
  for (const row of raw) {
    const {slug, key, programs, alternates} = row ?? {};
    if (typeof slug !== "string" || !/^bgm-[1-9]\d*$/.test(slug) ||
        typeof key !== "string" || !/^[1-9]\d*$/.test(key)) continue;
    const id = slug + "/" + key;
    if (seen.has(id)) { cuts.delete(id); continue; }
    seen.add(id);
    if (!valid(programs) || !valid(alternates) ||
        new Set([...programs, ...alternates]).size !== programs.length + alternates.length) continue;
    cuts.set(id, {programs: new Set(programs), alternates: new Set(alternates)});
  }
  return cuts;
}

function configuredCuts() {
  const file = "./alternateCuts.json";
  if (existsSync(file)) {
    try { return readAlternateCuts(JSON.parse(readFileSync(file, "utf8"))); }
    catch { console.warn("分集版本清单不可读，沿用原线路"); }
  }
  return readAlternateCuts([]);
}
const cuts = configuredCuts();

// 错集记录固定在具体入口。补到正篇后，只保留旧入口本身的手选提示。
export function readEpisodeWarnings(raw: unknown) {
  const warnings = new Map<string, {entry:string; note:string}>();
  if (!Array.isArray(raw)) return warnings;
  const seen = new Set<string>();
  for (const row of raw) {
    const {slug, key, entry, note} = row ?? {};
    if (typeof slug !== "string" || !/^bgm-[1-9]\d*$/.test(slug) ||
        typeof key !== "string" || !/^[1-9]\d*$/.test(key)) continue;
    const id = slug+"/"+key;
    if (seen.has(id)) { warnings.delete(id); continue; }
    seen.add(id);
    if (typeof entry !== "string" || !/^[a-f0-9]{64}$/.test(entry) ||
        typeof note !== "string" || !note.trim() || note.length > 120) continue;
    warnings.set(id,{entry,note:note.trim()});
  }
  return warnings;
}

function configuredWarnings() {
  const file = "./episodeWarnings.json";
  if (existsSync(file)) {
    try { return readEpisodeWarnings(JSON.parse(readFileSync(file, "utf8"))); }
    catch { console.warn("错集提示表不可读，沿用原线路"); }
  }
  return readEpisodeWarnings([]);
}
const warnings = configuredWarnings();

export function episodeWarning(slug: string, key: string, lines: Line[], index = warnings) {
  const row = index.get(slug+"/"+key);
  if (!row || !lines.length) return null;
  return lines.every(line => line.quality === "HLS" && !line.asset_key && sha(line.manifest) === row.entry)
    ? row.note : null;
}

// 只查本作品已登记的错线。当前话复用播放页的结果，其他话只读站内线路列表。
// 暂时无法确认时不自动续播，仍保留手选入口。播放页会根据当时的实际线路重新判断。
export async function manualKeys(slug: string, load: (key:string) => Promise<Line[]>, index = warnings) {
  const prefix = slug + "/";
  const keys = [...index.keys()].filter(id=>id.startsWith(prefix)).map(id=>id.slice(prefix.length));
  const held = new Set<string>();
  await Promise.all(keys.map(async key => {
    try {
      const entries = await load(key);
      if (!entries.length || episodeWarning(slug,key,entries,index)) held.add(key);
    } catch {
      held.add(key);
    }
  }));
  return held;
}

export function timedLines(slug: string, key: string, lines: Line[], index = timings, variants = cuts,
                           notices = warnings): Line[] {
  const id = slug + "/" + key;
  const review = variants.get(id);
  const wrong = notices.get(id);
  const entries = lines.map(line => (index.size || review || wrong) && line.quality === "HLS" && !line.asset_key
    ? sha(line.manifest) : undefined);
  const split = review && entries.some(entry => entry && review.programs.has(entry));
  // 唯一旧线沿用整页警告。另有可选正篇时，旧线不能抢在嵌入播放器前面或参与失败切换。
  const replacement = wrong && entries.some(entry => entry !== wrong.entry &&
    !(entry && split && review.alternates.has(entry)));
  return lines.map(({timing: _, alternateCut: _alternate, wrongEpisode: _wrong, ...line}, i) => {
    const entry = entries[i];
    if (!entry) return line;
    if (wrong && entry === wrong.entry) return replacement
      ? {...line, alternateCut:true, wrongEpisode:wrong.note}
      : {...line, wrongEpisode:wrong.note};
    if (split && review.alternates.has(entry)) return {...line, alternateCut: true};
    const timing = index.get(id + "/" + entry);
    return timing ? {...line, timing} : line;
  });
}

export function programEpisodes(slug: string, episodes: Episode[], active?: {key: string; lines: Line[]},
                                index = programs) {
  if (!index.size) return episodes;
  return episodes.map(ep => {
    const item = index.get(slug + "/" + ep.episode_key);
    if (!item || item.baseline !== ep.duration_seconds) return ep;
    if (active?.key === ep.episode_key && !active.lines.some(line =>
      line.quality === "HLS" && line.manifest === item.manifest)) return ep;
    return {...ep, duration_seconds: item.seconds};
  });
}

// 只读发布时核验的索引。来源更新或索引缺失时，单段节目沿用原线路。
// 两段节目由采集器直接验播完整索引，前半段不会作为备用播放地址。
export function editionLines(slug: string, key: string, lines: Line[], exists = existsSync, index = programs): Line[] {
  const item = index.get(slug + "/" + key);
  if (item) return lines.map(line => line.quality === "HLS" && line.manifest === item.manifest
    ? {...line, verifiedProgram: true} : line);
  if (slug !== "bgm-18692" || !/^[1-9]\d*$/.test(key)) return lines;
  return lines.map(line => {
    if (line.quality !== "HLS" || !line.manifest.startsWith("https://vip.lz-cdn17.com/")) return line;
    const id = sha(slug + "/" + key + "/" + sha(line.manifest));
    const path = "/media/editions/" + id + ".m3u8";
    return exists("./build/client" + path) ? {...line, manifest: path} : line;
  });
}
