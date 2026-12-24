import { readFileSync } from "node:fs";
import { catalog, indexed } from "./api.server";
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
  poster: string; year: number; tags: string[]; favorites: number; score: number;
  synopsis: string;
};
const file = process.env.IANIME_POPULAR;
const subjects: Subject[] = file ? JSON.parse(readFileSync(file, "utf8")) : [];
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

export function subject(slug:string) {
  const row = index.get(slug);
  return row && {...row, ...scheduleInfo(row,Date.now()/1000)};
}

function fromSeries(s:Series, i:number):Subject {
  return {id:0, slug:s.slug, position:i+1, title:s.title, native:s.title, poster:s.artwork,
    year:s.year, tags:s.tags, favorites:0, score:0, synopsis:s.synopsis};
}

export async function collection() {
  const [available, waiting] = await Promise.all([catalog(), indexed().catch(() => [])]);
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
    return { ...row, ...info, live, pending:pending.get(row.slug) || 0 };
  });
}

export function card(row:Awaited<ReturnType<typeof collection>>[number]) {
  const {slug, title, ranks, year, poster, score, live, pending, tags, format, status, season} = row;
  return {slug,title,ranks,year,poster,score,episodes:live?.episode_count || 0,pending,
    tags:tags.slice(0,3),format,status,season,latest:live?.latest_episode ?? 0,total:live?.total_episodes ?? null};
}

export function weeklyEntries(rows:Awaited<ReturnType<typeof collection>>) {
  return rows.flatMap(row=>row.slot == null || !row.weekday ? [] :
    [{...card(row), slot:row.slot, weekday:row.weekday}]).sort((a,b)=>a.slot-b.slot);
}
