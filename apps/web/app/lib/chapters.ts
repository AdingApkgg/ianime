import type {components} from "./schema";

export type Chapter = components["schemas"]["Chapter"];

// 季内号用于匹配选集。累计号只展示，数组位置、累计号都不能作为播放路由。
export function readChapters(data: unknown): Chapter[] {
  if (!Array.isArray(data) || data.length>10000) throw Error("章节目录无效");
  const ids = new Set<number>(), numbers = new Set<number>();
  let last = 0;
  for (const row of data) {
    if (!row || !Number.isSafeInteger(row.chapter_id) || row.chapter_id<=0 || ids.has(row.chapter_id) ||
        !Number.isSafeInteger(row.number) || row.number<=0 || numbers.has(row.number) ||
        typeof row.episode_key!=="string" || !/^[1-9]\d{0,5}$/.test(row.episode_key) ||
        Number(row.episode_key)<=last || typeof row.title!=="string" ||
        (row.air_date!=null && (typeof row.air_date!=="string" || !/^\d{4}-\d{2}-\d{2}$/.test(row.air_date)))) {
      throw Error("章节编号或归属有冲突");
    }
    ids.add(row.chapter_id);
    numbers.add(row.number);
    last=Number(row.episode_key);
  }
  return data;
}

export function chapterList(chapters: Chapter[], live: string[], pending: string[], reverse: boolean, manual: string[] = []) {
  const playable = new Set(live), waiting = new Set(pending), held = new Set(manual);
  const rows = chapters.map(chapter => {
    const key = chapter.episode_key;
    const mode = held.has(key) ? "manual" : playable.has(key) ? "live" : waiting.has(key) ? "pending" : "missing";
    return {chapter, mode} as const;
  });
  return reverse ? rows.reverse() : rows;
}
