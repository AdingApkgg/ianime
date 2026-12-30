import {libraryPath, seriesPath, type TitleRef} from "./urls";

export const statusLabels = {airing:"连载中", finished:"已完结", upcoming:"未开播"};
export const sortLabels = {added:"最近收录", eps:"可播集数", score:"评分最高", favorites:"收藏最多", newest:"最新开播", oldest:"最早开播", title:"名称排序"};
export const facets = ["tag", "year", "status", "format", "platform"] as const;
export type Facet = typeof facets[number];

type Entry = {
  title:string; native:string; year:number|null; searchNames?:string[]; synopsis:string; tags:string[]; votes?:number; favorites:number; score:number;
  status?:keyof typeof statusLabels; format?:string; platforms?:string[]; season?:string; beginAt?:number;
  live?:{episode_count:number; tags:string[]; synopsis:string; title:string};
};

const tagsOf = (row:Entry) => [...new Set([...row.tags,...row.live?.tags ?? []])];
const normalize = (text:string) => text.normalize("NFKC").toLowerCase();

export function libraryOptions(rows:Entry[]) {
  function popular(values:string[]) {
    const counts = new Map<string,number>();
    for (const v of values) if (v) counts.set(v,(counts.get(v) || 0)+1);
    return [...counts.keys()].sort((a,b)=>counts.get(b)!-counts.get(a)!);
  }
  return {
    tag:popular(rows.flatMap(tagsOf)),
    year:popular(rows.map(r=>r.year==null ? "" : String(r.year))).sort().reverse(),
    format:popular(rows.map(r=>r.format ?? "")),
    platform:popular(rows.flatMap(r=>r.platforms ?? [])),
    status:Object.keys(statusLabels),
    season:popular(rows.map(r=>r.season ?? "")).sort().reverse(),
  };
}

export function filterLibrary<T extends Entry>(rows:T[], params:URLSearchParams, currentSeason:string) {
  const query = normalize(params.get("q")?.trim().slice(0,120) || "");
  const name = query.replace(/\s+/g,"");
  const season = params.get("season")==="current" ? currentSeason : params.get("season");
  const play = params.get("play")==="1";
  const tags = params.getAll("tag").filter(Boolean);
  const platforms = params.getAll("platform").filter(Boolean);
  const years = params.getAll("year").filter(Boolean);
  const states = params.getAll("status").filter(Boolean);
  const formats = params.getAll("format").filter(Boolean);
  const result = rows.filter(row=>{
    if (play && !row.live?.episode_count) return false;
    if (season && row.season!==season) return false;
    if (years.length && !years.includes(String(row.year))) return false;
    if (states.length && !states.includes(row.status ?? "")) return false;
    if (formats.length && !formats.includes(row.format ?? "")) return false;
    if (platforms.length && !row.platforms?.some(v=>platforms.includes(v))) return false;
    if (!tags.length && !query) return true;
    const labels = tagsOf(row);
    if (!tags.every(tag=>labels.includes(tag))) return false;
    return !query || row.searchNames?.some(t=>t.includes(name)) ||
      [row.title,row.native,row.synopsis,row.year==null?"":String(row.year),row.live?.title,row.live?.synopsis,
      row.format,...labels,...row.platforms ?? []].some(t=>t && normalize(t).includes(query));
  });
  const dateOrder = (a:Entry,b:Entry) => (a.year??0)-(b.year??0) || (a.season ?? "").localeCompare(b.season ?? "") ||
    (a.beginAt ?? 0)-(b.beginAt ?? 0);
  switch (params.get("sort")) {
    case "eps": return result.sort((a,b)=>(b.live?.episode_count ?? 0)-(a.live?.episode_count ?? 0));
    case "added": return result.reverse();
    case "score": return result.sort((a,b)=>b.score-a.score || (b.votes ?? 0)-(a.votes ?? 0));
    case "favorites": return result.sort((a,b)=>b.favorites-a.favorites);
    case "newest": return result.sort((a,b)=>dateOrder(b,a));
    case "oldest": return result.sort((a,b)=>a.year===null || b.year===null ? Number(a.year===null)-Number(b.year===null) : dateOrder(a,b));
    case "title": return result.sort((a,b)=>a.title.localeCompare(b.title,"zh-CN"));
    default: return name && !params.has("board") ? result.sort((a,b)=>
      Number(!!b.searchNames?.includes(name))-Number(!!a.searchNames?.includes(name))) : result;
  }
}

export function libraryUrl(params:URLSearchParams, key:string, value?:string) {
  const next = new URLSearchParams(params);
  next.delete("page");
  if (!value) next.delete(key);
  else if (facets.some(f=>f===key)) {
    if (next.getAll(key).includes(value)) next.delete(key,value);
    else next.append(key,value);
  } else next.set(key,value);
  return libraryPath(next);
}

export function paginate<T>(rows:T[], requested:number, pageSize=24) {
  const pages = Math.max(1,Math.ceil(rows.length/pageSize));
  const page = Math.max(1,Math.min(pages,Math.floor(requested) || 1));
  return {page,pages,count:rows.length,items:rows.slice((page-1)*pageSize,page*pageSize)};
}

export function historyPath(row:TitleRef & {episodes:number; latest:number}, key:string) {
  const path = seriesPath(row);
  // 仅有集数和最大集号时，无法保证不连续的历史分集仍有线路。
  return row.episodes===row.latest && /^[1-9]\d*$/.test(key) && Number(key)<=row.latest ? path+"/"+key : path;
}
