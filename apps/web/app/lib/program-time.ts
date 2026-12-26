// 进度和换线以节目时间为准。保持播放源的签名清单原样，只换算已确认的差异。
type Fragment = {start: number; duration: number; cc: number};
export type Insertion = {start: number; length: number};
const extra = [5567,2933,5700,3333,1533];

export function insertion(slug: string, source: string, fragments: readonly Fragment[]): Insertion | undefined {
  if (slug !== "bgm-40388" || !source.startsWith("https://vip.dytt-hot.com/")) return;
  const first = fragments[74], next = fragments[79];
  if (!first || !next || first.cc === fragments[73]?.cc || next.cc === fragments[78]?.cc ||
      !(first.start >= 285 && first.start <= 310) ||
      !extra.every((ms, i) => Math.round(fragments[74+i]?.duration * 1000) === ms) ||
      Math.round((next.start - first.start)*1000) !== 19066) return;
  return {start: first.start, length: next.start - first.start};
}

export function programTime(seconds: number, mark?: Insertion) {
  if (!mark || seconds < mark.start) return seconds;
  return Math.max(mark.start, seconds - mark.length);
}

export function sourceTime(seconds: number, mark?: Insertion) {
  return mark && seconds >= mark.start ? seconds + mark.length : seconds;
}
