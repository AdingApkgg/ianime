import { existsSync, readdirSync, readFileSync } from "node:fs";
import { lookupSlug } from "./urls";
import { catalog, indexed } from "./api.server";
import { collectionCache } from "./collection-cache.server";
import type { Series } from "./library";
import { scheduleInfo, type Schedule } from "./schedule";
export { currentSeason } from "./schedule";

const boards = [
  {key:"trends", label:"热度", limit:240},
  {key:"rank", label:"排名", limit:1200},
  {key:"collects", label:"收藏", limit:1200},
] as const;
type Board = typeof boards[number];
type Subject = Schedule & {
  id: number; slug: string; position: number; title: string; native: string;
  ranks?: Partial<Record<Board["key"],number>>;
  poster: string; year: number|null; tags: string[]; favorites: number; score: number;
  synopsis: string;
};
const file = process.env.IANIME_POPULAR;
const subjects: Subject[] = file ? JSON.parse(readFileSync(file, "utf8")) : [];
type Credits = {aliases?:string[]; votes:number; studio:string; director:string; cast:string[]; related:number[]; total:number|null};
const metadata = process.env.IANIME_DISCOVERY || "discovery.json";
const credits:Record<number,Credits> = file && existsSync(metadata)
  ? JSON.parse(readFileSync(metadata,"utf8")) : {};
const covers = new Map<number,string>();
if (file && existsSync("build/client/covers")) {
  for (const path of readdirSync("build/client/covers")) {
    const match = /^(\d+)-[a-f0-9]{12}\.(jpg|webp|png)$/.exec(path);
    if (match) covers.set(Number(match[1]),"/covers/"+path);
  }
}
const index = new Map(subjects.map(item => [item.slug, item]));
if (file && (index.size !== subjects.length || subjects.length < 1200 ||
  new Set(subjects.map(s=>s.id)).size !== subjects.length ||
  subjects.some((s, i) => s.position !== i+1 || !s.id || !s.title || !s.poster.startsWith("https://")))) {
  throw new Error("热门目录无效");
}

// Only the original single-list snapshot used insertion order as collection rank.
if (subjects.length === 1200 && subjects.every(s=>s.ranks === undefined)) {
  for (const s of subjects) s.ranks = {collects:s.position};
}
export const availableBoards = boards.filter(({key,limit})=>{
  const positions = new Set<number>();
  for (const s of subjects) {
    const n = s.ranks?.[key];
    if (n === undefined) continue;
    if (!Number.isInteger(n) || n < 1 || n > limit || positions.has(n)) {
      throw new Error("榜单名次无效 " + key);
    }
    positions.add(n);
  }
  return positions.size > 0;
});
export function ranked<T extends Subject>(rows:T[], board?:Board) {
  if (!board) return rows;
  const rank = (s:T) => s.ranks?.[board.key] ?? 0;
  return rows.filter(s=>rank(s)>0).sort((a,b)=>rank(a)-rank(b));
}
export function rankLabel(row:Subject) {
  const board = availableBoards.find(b=>row.ranks?.[b.key]);
  return board ? board.label+" #"+row.ranks?.[board.key] : "日漫";
}

const byId = new Map(subjects.map(s=>[s.id,s]));
const people = new Map<string,Set<number>>();
const names = new Map<string,string[]>();
const normalized = (s:string)=>s.normalize("NFKC").toLowerCase().replace(/\s+/g,"");
for (const row of subjects) {
  names.set(row.slug, [...new Set([row.title,row.native,...credits[row.id]?.aliases ?? []].map(normalized))]);
  row.poster = covers.get(row.id) ?? row.poster.replace(/\?type=large$/,"?type=common");
  for (const actor of credits[row.id]?.cast ?? []) {
    if (!people.has(actor)) people.set(actor,new Set());
    people.get(actor)!.add(row.id);
  }
}
export const castIndex = Array.from(people,([name,entries])=>({name,count:entries.size}))
  .sort((a,b)=>b.count-a.count || a.name.localeCompare(b.name,"ja"));
export function castTitles(name:string) {
  return people.get(name);
}
export function slugFor(segment:string) {
  const slug=lookupSlug(segment,subjects);
  if (!slug) throw new Response(null,{status:404});
  return slug;
}
export function subject(slug:string) {
  const row = index.get(slug);
  if (!row) return;
  const info = credits[row.id];
  const related = (info?.related ?? []).flatMap(id=>{
    const r=byId.get(id);
    return r ? [{slug:r.slug,position:r.position,title:r.title,poster:r.poster,year:r.year}] : [];
  }).slice(0,12);
  return {...row, ...scheduleInfo(row,Date.now()/1000), info:info && {...info,related}};
}

export function suggestions(q:string) {
  const key=normalized(q);
  if (!key || key.length>60) return [];
  const matches=subjects.filter(row=>names.get(row.slug)?.some(t=>t.includes(key)));
  return matches.sort((a,b)=>Number(names.get(b.slug)!.includes(key))-Number(names.get(a.slug)!.includes(key)))
    .slice(0,7).map(({title,slug,position,poster,year})=>({title,slug,position,poster,year}));
}

function fromSeries(s:Series):Subject {
  return {id:0, slug:s.slug, position:0, title:s.title, native:s.title, poster:s.artwork,
    year:s.year, tags:s.tags, favorites:0, score:0, synopsis:s.synopsis};
}

function joinCatalog(available:Series[],waiting:Awaited<ReturnType<typeof indexed>>,offline=false) {
  const bySlug = new Map(available.map(s => [s.slug,s]));
  const pending = new Map(waiting.map(s => [s.slug, s.pending]));
  // 三榜只是目录的一部分。已发布的榜外日漫仍以原 slug 参加检索、追番和历史。
  const extra = available.filter(s=>!index.has(s.slug)).map(fromSeries);
  const now = Date.now()/1000;
  return [...subjects,...extra].map(row => {
    const live = bySlug.get(row.slug);
    const info = scheduleInfo(row,now);
    const legacy = /^(\d{4})年([冬春夏秋])季$/.exec(live?.season_name ?? "");
    if (!info.season && legacy) info.season = legacy[1]+"-Q"+("冬春夏秋".indexOf(legacy[2])+1);
    return { ...row, ...info, live, offline, searchNames:names.get(row.slug), votes:credits[row.id]?.votes ?? 0, pending:pending.get(row.slug) || 0 };
  });
}

// 合并同时到达的目录请求。缓存仅供列表展示，选集、线路与解析仍实时读取。
async function collect() {
  const [available,waiting]=await Promise.all([catalog(),indexed().catch(()=>[])]);
  return joinCatalog(available,waiting);
}
type Rows = ReturnType<typeof joinCatalog>;
// 冷启动或长时间中断时只返回已审定的目录，不把接口故障当成没有线路。
export const collection = file ? collectionCache(collect,()=>joinCatalog([],[],true)) : collect;

export function byRating(a:Rows[number],b:Rows[number]) {
  return b.score-a.score || b.votes-a.votes || a.position-b.position;
}

export function card(row:Awaited<ReturnType<typeof collection>>[number]) {
  const {slug, title, ranks, year, poster, score, live, pending, tags, format, status, season} = row;
  return {slug,position:row.position,title,ranks,year,poster,score,offline:row.offline,votes:row.votes,episodes:live?.episode_count || 0,pending,
    tags:tags.slice(0,3),format,status,season,latest:live?.latest_episode ?? 0,total:live?.total_episodes ?? null};
}

export function weeklyEntries(rows:Awaited<ReturnType<typeof collection>>) {
  return rows.flatMap(row=>row.slot == null || !row.weekday ? [] :
    [{...card(row), slot:row.slot, weekday:row.weekday}]).sort((a,b)=>a.slot-b.slot);
}
