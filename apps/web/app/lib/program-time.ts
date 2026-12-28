// 进度和换线以节目时间为准。保持播放源的签名清单原样，只换算已确认的差异。
type Fragment = {start: number; duration: number; cc: number};
// start 是当前源中的时间。正数为此源多出的片段，负数为此源缺少的原版片段。
type Edit = {start: number; length: number};
export type Timeline = readonly Edit[];
// 逐话校准只随命中的播放入口下发。分片起点、长度用毫秒，转场沿用播放器的秒。
export type LineTiming = {
  parts: readonly [number, number, number][];
  edits: Timeline;
};

export function verifiedTimeline(timing: LineTiming, fragments: readonly Fragment[]): Timeline | undefined {
  if (!fragments.length || fragments.length !== timing.parts.length) return;
  for (const [i, f] of fragments.entries()) {
    const [start, duration, cc] = timing.parts[i];
    if (Math.round(f.start * 1000) !== start || Math.round(f.duration * 1000) !== duration || f.cc !== cc) return;
  }
  return timing.edits;
}
const extra = [5567,2933,5700,3333,1533];
const seven = [6000,3000,3000,3000,3000,6000,1760];
const short = [3000,3000,5000,3000,3000,640];
const nine = [3000,3000,3000,3000,3000,3000,3000,3000,1760];

function match(parts: readonly Fragment[], index: number, times: readonly number[],
               from: number, to: number, terminal = false): Edit | undefined {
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

function single(mark?: Edit) {
  return mark && [mark];
}

// 乌龙派出所的短版。按原版的节目进度保存，保留原有收藏和跨端续播的坐标。
// 清单指纹和各处转场均按话核对，不能把一集的剪辑位置套给同一来源的其他集。
const kochikame: Record<string, {
  count: number; first: number; end: number; index: number; start: number;
  intro: number; cuts: Timeline;
}> = {
  "118": {count:342,first:5000,end:1373.371,index:71,start:301.667,intro:73,
    cuts:[{start:673.6,length:-11.4},{start:871.8,length:-14.5}]},
  "121": {count:342,first:5556,end:1374.816,index:74,start:305.5,intro:96.5,cuts:[]},
  "154": {count:344,first:5389,end:1393.982,index:72,start:303.444,intro:84,
    cuts:[{start:660.3,length:7.8}]},
  "155": {count:338,first:7722,end:1359.982,index:69,start:302.611,intro:96.1,
    cuts:[{start:748.4,length:-12.1}]},
  "167": {count:343,first:5056,end:1371.927,index:75,start:303,intro:90.9,
    cuts:[{start:701.1,length:-6.2}]},
};

export function timeline(slug: string, episode: string, source: string, fragments: readonly Fragment[]): Timeline | undefined {
  const lz = source.startsWith("https://v.cdnlz19.com/");
  if (slug === "bgm-2166" && lz) {
    const row = Object.hasOwn(kochikame,episode) && kochikame[episode];
    const first = fragments[0], last = fragments[fragments.length-1];
    if (!row || fragments.length !== row.count || Math.round(first.duration*1000) !== row.first ||
        Math.abs(last.start + last.duration - row.end) > .003 ||
        fragments.some((f,i)=>f.cc !== (i<row.index ? 0 : i<row.index+seven.length ? 1 : 2))) return;
    const gap = match(fragments,row.index,seven,row.start-.002,row.start+.002);
    return gap && [{start:0,length:-row.intro},gap,...row.cuts];
  }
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
  if (!lz && !source.startsWith("https://vip.dytt-hot.com/") &&
      !/^https:\/\/anime\.saop\.cc\/media\/chapters\/[a-f0-9]{64}\.m3u8$/.test(source)) return;
  const start = lz ? 75 : 74, times = lz ? seven : extra;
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

export function sourceTime(seconds: number, marks?: Timeline, duration?: number) {
  let position = seconds;
  for (const mark of marks ?? []) {
    if (position < mark.start) break;
    // 原版落在删节里时，短版从下一场开始。避免负进度和片尾换线从零重播。
    position = Math.max(mark.start, position + mark.length);
  }
  if (marks && duration && position >= duration) return Math.max(0,duration-1);
  return position;
}
