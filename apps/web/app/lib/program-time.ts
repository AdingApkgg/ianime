// 进度和换线以节目时间为准。保持播放源的签名清单原样，只换算已确认的差异。
type Fragment = {start: number; duration: number; cc: number};
type Insertion = {start: number; length: number};
export type Timeline = readonly Insertion[];
const extra = [5567,2933,5700,3333,1533];
const short = [3000,3000,5000,3000,3000,640];
const nine = [3000,3000,3000,3000,3000,3000,3000,3000,1760];

function match(parts: readonly Fragment[], index: number, times: readonly number[],
               from: number, to: number, terminal = false): Insertion | undefined {
  const first = parts[index], end = index + times.length;
  const last = parts[end-1], next = parts[end];
  if (!first || !last || first.cc === parts[index-1]?.cc ||
      !(first.start >= from && first.start <= to) ||
      (terminal ? end !== parts.length : !next || next.cc === last.cc) ||
      !times.every((ms,i)=>Math.round(parts[index+i]?.duration*1000) === ms)) return;
  const length = (next?.start ?? last.start + last.duration) - first.start;
  if (Math.round(length * 1000) !== times.reduce((a,b)=>a+b,0)) return;
  return {start:first.start,length};
}

function single(mark?: Insertion) {
  return mark && [mark];
}

export function timeline(slug: string, episode: string, source: string, fragments: readonly Fragment[]): Timeline | undefined {
  if (slug === "bgm-36359") {
    if (episode === "34" && source.startsWith("https://s1.bfllvip.com/") && fragments.length === 1330)
      return single(match(fragments,660,nine,660.67,660.69));
    // 三处必须同时命中。最后一段位于片尾，没有后继分片。
    if (episode !== "83" || !source.startsWith("https://bfikuncdn.com/") || fragments.length !== 679) return;
    const a = match(fragments,87,short,175.89,175.92);
    const b = match(fragments,430,short,866.30,866.33);
    const c = match(fragments,673,short,1357.20,1357.23,true);
    return a && b && c && [a,b,c];
  }
  if (slug !== "bgm-40388") return;
  const lz = source.startsWith("https://v.cdnlz19.com/");
  if (!lz && !source.startsWith("https://vip.dytt-hot.com/") &&
      !/^https:\/\/anime\.saop\.cc\/media\/chapters\/[a-f0-9]{64}\.m3u8$/.test(source)) return;
  const start = lz ? 75 : 74, times = lz ? [6000,3000,3000,3000,3000,6000,1760] : extra;
  return single(match(fragments,start,times,285,310));
}

export function programTime(seconds: number, marks?: Timeline) {
  let elapsed = 0;
  for (const mark of marks ?? []) {
    if (seconds <= mark.start) break;
    elapsed += Math.min(mark.length, seconds - mark.start);
  }
  return seconds - elapsed;
}

export function sourceTime(seconds: number, marks?: Timeline) {
  let position = seconds;
  for (const mark of marks ?? []) {
    if (position < mark.start) break;
    position += mark.length;
  }
  return position;
}
