// 进度和换线以节目时间为准。保持播放源的签名清单原样，只换算已确认的差异。
type Fragment = {start: number; duration: number; cc: number};
export type Insertion = {start: number; length: number};
const extra = [5567,2933,5700,3333,1533];

export function insertion(slug: string, source: string, fragments: readonly Fragment[]): Insertion | undefined {
  if (slug !== "bgm-40388") return;
  const lz = source.startsWith("https://v.cdnlz19.com/");
  if (!lz && !source.startsWith("https://vip.dytt-hot.com/") &&
      !/^https:\/\/anime\.saop\.cc\/media\/chapters\/[a-f0-9]{64}\.m3u8$/.test(source)) return;
  const start = lz ? 75 : 74, times = lz ? [6000,3000,3000,3000,3000,6000,1760] : extra;
  const end = start + times.length;
  const first = fragments[start], next = fragments[end];
  if (!first || !next || first.cc === fragments[start-1]?.cc || next.cc === fragments[end-1]?.cc ||
      !(first.start >= 285 && first.start <= 310) ||
      !times.every((ms, i) => Math.round(fragments[start+i]?.duration * 1000) === ms) ||
      Math.round((next.start - first.start)*1000) !== (lz ? 25760 : 19066)) return;
  return {start: first.start, length: next.start - first.start};
}

export function programTime(seconds: number, mark?: Insertion) {
  if (!mark || seconds < mark.start) return seconds;
  return Math.max(mark.start, seconds - mark.length);
}

export function sourceTime(seconds: number, mark?: Insertion) {
  return mark && seconds >= mark.start ? seconds + mark.length : seconds;
}
