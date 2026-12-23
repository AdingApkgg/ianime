import { readFileSync } from "node:fs";
import { catalog, indexed } from "./api.server";
import type { Series } from "./library";

type Subject = {
  id: number; slug: string; position: number; title: string; native: string;
  poster: string; year: number; tags: string[]; favorites: number; score: number;
  synopsis: string;
};
const file = process.env.IANIME_POPULAR;
const subjects: Subject[] = file ? JSON.parse(readFileSync(file, "utf8")) : [];
const index = new Map(subjects.map(item => [item.slug, item]));
if (file && (index.size !== 1200 || subjects.length !== 1200 ||
  subjects.some((s, i) => s.position !== i+1 || !s.id || !s.title || !s.poster.startsWith("https://")))) {
  throw new Error("热门目录无效");
}

export const subject = (slug: string) => index.get(slug);
export async function collection() {
  const [available, waiting] = await Promise.all([catalog(), indexed().catch(() => [])]);
  const bySlug = new Map(available.map(s => [s.slug,s]));
  const pending = new Map(waiting.map(s => [s.slug, s.pending]));
  const rows = subjects.length ? subjects : available.map((s,i) => ({
    id:0, slug:s.slug, position:i+1, title:s.title, native:s.title, poster:s.artwork,
    year:s.year, tags:s.tags, favorites:0, score:0, synopsis:s.synopsis
  }));
  return rows.map(row => ({ ...row, live: bySlug.get(row.slug), pending:pending.get(row.slug) || 0 }));
}

export function card({slug, title, position, year, poster, score, live, pending}: Subject & {live?: Series; pending:number}) {
  return {slug, title, position, year, poster, score, episodes: live?.episode_count || 0, pending};
}
