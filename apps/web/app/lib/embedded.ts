import entries from "../../../../tools/import/embedded_players.json";
import backups from "../../../../tools/import/embedded_backups.json";
import programs from "../../../../tools/import/embedded_programs.json";
import type {Line} from "./library";

type Frame = {src:string;origin:string};
type Playback = Frame & {parts:Frame[]};

// 整话也用已验过的 CID 固定内容。P 号只用于打开原投稿，不能按日版集号计算。
const groups = [...backups, ...programs.map(({subject,id,episode,part,cid,seconds}) => ({
  subject, id, episodes:[{episode, parts:[[part,cid,seconds]]}],
}))];

function backup(slug:string,key:string): Frame[] {
  for (const group of groups) {
    if (slug!=="bgm-"+group.subject || !/^BV[0-9A-Za-z]{10}$/.test(group.id)) continue;
    const entry = group.episodes.find(e=>key===String(e.episode));
    if (!entry) continue;
    if (entry.parts.length<1 || entry.parts.length>2 ||
      !entry.parts.every(([p,cid],i)=> Number.isSafeInteger(p) && p>0 && p<=10000 &&
        Number.isSafeInteger(cid) && cid>0 && cid<1e14 &&
        (i===0 || (entry.parts[0][0]+1===p && entry.parts[0][1]!==cid)))) return [];
    // cid 决定实际播放的内容。p 同时用于打开原稿件，不能由接口指定。
    return entry.parts.map(([p,cid])=>({
      src:`https://player.bilibili.com/player.html?bvid=${group.id}&cid=${cid}&p=${p}&autoplay=0&danmaku=0`,
      origin:`https://www.bilibili.com/video/${group.id}/?p=${p}`,
    }));
  }
  return [];
}

// 只接受已复核的站外播放器。不能把接口返回的任意地址传给 iframe。
export function embeddedSource(slug: string, key: string, line: Line): Playback | undefined {
  if (line.quality !== "EMBED" || line.asset_key) return;
  const parts = backup(slug,key);
  if (parts.length) {
    if (line.manifest===parts[0].src && line.origin===parts[0].origin) return {...parts[0],parts};
    return;
  }
  const entry = entries.find(e => slug === "bgm-" + e.subject && key === String(e.episode));
  if (!entry || !/^(?:av[1-9]\d{0,15}|BV[0-9A-Za-z]{10})$/.test(entry.id)) return;
  const param = entry.id.startsWith("av") ? "aid=" + entry.id.slice(2) : "bvid=" + entry.id;
  const src = "https://player.bilibili.com/player.html?" + param + "&p=1&autoplay=0&danmaku=0";
  const origin = "https://www.bilibili.com/video/" + entry.id + "/";
  if (line.manifest === src && line.origin === origin) return {src,origin,parts:[{src,origin}]};
}

export function usableLines(slug: string, key: string, lines: Line[]) {
  return lines.filter(line => line.quality !== "EMBED" || embeddedSource(slug, key, line));
}
