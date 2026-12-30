import {expect, test} from "bun:test";
import {createHash} from "node:crypto";
import {editionLines, editionPath, episodeWarning, manualKeys, programEpisodes, readEpisodeWarnings, readPrograms, readLineTimings, readAlternateCuts, timedLines} from "../app/lib/edition.server";
import {nextLine, recordLine} from "../app/lib/line-health";
import {timeline, programTime, sourceTime, verifiedTimeline} from "../app/lib/program-time";
import {readList} from "../app/lib/archive";

const url = "https://vip.lz-cdn17.com/file/index.m3u8";
const line = {id:1, name:"一", quality:"HLS", manifest:url};
const sha = (v: string) => createHash("sha256").update(v).digest("hex");
const path = "/media/editions/" + sha("bgm-18692/23/" + sha(url)) + ".m3u8";

test("旧线警示只限已核实的单入口，不能跟着源名称或编号迁移", () => {
  const row = {slug:"bgm-2166", key:"189", entry:sha(url), note:"旧版是第 190 话。"};
  const rules = readEpisodeWarnings([row]);
  const notice = (lines:typeof line[]) => episodeWarning(row.slug, row.key, lines, rules);
  expect(notice([line])).toBe(row.note);
  expect(notice([{...line,name:"另一名称"}])).toBe(row.note);
  expect(episodeWarning(row.slug,"190",[line],rules)).toBeNull();
  expect(episodeWarning("bgm-40388",row.key,[line],rules)).toBeNull();
  expect(notice([])).toBeNull();
  expect(notice([line,{...line,id:2,manifest:url+"?updated"}])).toBeNull();
  expect(notice([{...line,manifest:url+"?updated"}])).toBeNull();
  expect(notice([{...line,quality:"EMBED"}])).toBeNull();
  expect(episodeWarning(row.slug,row.key,[{...line,asset_key:"file"}],rules)).toBeNull();
  for (const bad of [null,{},[row,row],[row,{...row,note:""}],[{...row,entry:url}],
    [{...row,slug:"other"}],[{...row,key:"0189"}],[{...row,note:" "}],[{...row,note:"x".repeat(121)}]]) {
    expect(readEpisodeWarnings(bad).size).toBe(0);
  }
});

test("选集仅复核同部番有错线记录的话，补回正篇或换址后自动恢复", async () => {
  const slug="bgm-40388";
  const rules=readEpisodeWarnings(["65","66","67","68","69"].map(key=>({
    slug,key,entry:sha(url),note:"旧线错集。",
  })));
  const calls:string[]=[];
  const load=async (key:string) => {
    calls.push(key);
    if (key==="65") return [line,{...line,id:2,quality:"EMBED",manifest:"https://player.invalid/replacement"}];
    if (key==="67") return [{...line,manifest:url+"?new"}];
    if (key==="68") throw Error("读取超时");
    if (key==="69") return [];
    return [line];
  };
  expect((await manualKeys("bgm-4038",load,rules)).size).toBe(0);
  expect(calls).toEqual([]);
  expect(await manualKeys(slug,load,rules)).toEqual(new Set(["66","68","69"]));
  expect(calls.sort()).toEqual(["65","66","67","68","69"]);
  expect((await manualKeys(slug,async()=>[{...line,manifest:url+"?fixed"}],rules)).size).toBe(0);
});

test("补回正篇后旧错集仍只可手选，正篇下架后恢复整页警示", () => {
  const row = {slug:"bgm-2166",key:"189",entry:sha(url),note:"旧版是第 190 话。"};
  const rules = readEpisodeWarnings([row]);
  const mark = (lines: typeof line[]) => timedLines(row.slug,row.key,lines,new Map(),new Map(),rules);
  const clip = {...line,id:2,quality:"EMBED",manifest:"https://player.invalid/program"};
  const both = mark([line,clip]);
  expect(both[0]).toEqual({...line,alternateCut:true,wrongEpisode:row.note});
  expect(both[1]).toEqual(clip);
  expect(episodeWarning(row.slug,row.key,both,rules)).toBeNull();
  expect(nextLine(both)).toBe(1);
  expect(nextLine(both,new Set([1]))).toBe(-1);
  expect(nextLine(mark([clip,line]))).toBe(0);
  const alone = mark([line]);
  expect(alone[0].alternateCut).toBeUndefined();
  expect(episodeWarning(row.slug,row.key,alone,rules)).toBe(row.note);
  expect(episodeWarning(row.slug,row.key,mark([line,{...line,id:2}]),rules)).toBe(row.note);
  expect(mark([{...line,manifest:url+"?new"},clip])[0].wrongEpisode).toBeUndefined();
  expect(timedLines(row.slug,"190",both,new Map(),new Map(),rules)).toEqual([line,clip]);
});

test("合辑仍可手选，主机偏好和正篇故障都不能把用户带到相邻集", () => {
  const a = {...line, id: 2, manifest:"https://full-a.invalid/5.m3u8"};
  const b = {...line, id: 3, manifest:"https://full-b.invalid/5.m3u8"};
  const alt = {...line, manifest:"https://collection.invalid/5.m3u8"};
  const row = {slug:"bgm-40388",key:"5",programs:[sha(a.manifest),sha(b.manifest)],alternates:[sha(alt.manifest)]};
  const cuts = readAlternateCuts([row]);
  const mark = (all: typeof line[], slug=row.slug, key=row.key) => timedLines(slug,key,all,new Map(),cuts);
  const lines = mark([alt,a,b]);
  expect(lines).toEqual([{...alt,alternateCut:true},a,b]);
  recordLine(alt,false);
  expect(nextLine(lines)).toBe(1);
  expect(nextLine(lines,new Set([1]))).toBe(2);
  expect(nextLine(lines,new Set([1,2]))).toBe(-1);
  recordLine(b,false);
  recordLine(lines[0],false);
  expect(nextLine(lines)).toBe(2);
  expect(mark([alt,b])[0].alternateCut).toBeTrue();
  expect(mark([alt])).toEqual([alt]);
  expect(mark([alt,a],"bgm-123")).toEqual([alt,a]);
  expect(mark([alt,a],row.slug,"6")).toEqual([alt,a]);
  expect(mark([alt,{...a,manifest:a.manifest+"?new"}])[0].alternateCut).toBeUndefined();
  expect(mark([{...alt,manifest:alt.manifest+"?new"},a])[0].alternateCut).toBeUndefined();
  expect(mark([alt,{...a,quality:"EMBED"}])[0].alternateCut).toBeUndefined();
  expect(timedLines(row.slug,row.key,[{...alt,alternateCut:true}],new Map(),cuts)).toEqual([alt]);
});

test("冲突、空表或重复的版本清单不改变分集", () => {
  const row = {slug:"bgm-40388",key:"7",programs:[sha("a")],alternates:[sha("b")]};
  for (const raw of [null,{},[row,row], [row,{...row,programs:[]}], [{...row,programs:[]}],
    [{...row,alternates:row.programs}], [{...row,alternates:[url]}], [{...row,key:"07"}],
    [{...row,programs:[sha("a"),sha("a")]}]]) expect(readAlternateCuts(raw).size).toBe(0);
});
test("变长清单必须完整保留核准的正篇，只接受一段独立且唯一的额外分片", () => {
  const parts = [[0,5000,1],[5000,4000,1],[9000,7000,2],[16000,6000,2],[22000,5000,3]];
  const row = {slug:"bgm-2166",key:"188",entry:sha(url),parts,cuts:[[12000,-25760]],extraMs:17640};
  const read = (cfg:typeof row) => timedLines(row.slug,row.key,[line],readLineTimings([cfg]))[0].timing!;
  const mapped = read(row);
  const parse = (p:number[][]) => p.map(([start,duration,cc]) => ({start:start/1000,duration:duration/1000,cc}));
  // 分别在原清单断点和非断点插入同一段。节目时间线不能跟着源内坐标漂移。
  function insert(i:number) {
    const [at,,counter]=parts[i], cc=parts[i-1][2]+1;
    let t=at;
    const extra=[3000,3000,5000,3000,3000,640].map(ms=>{
      const segment=[t,ms,cc];
      t+=ms;
      return segment;
    });
    return parse([...parts.slice(0,i),...extra,
      ...parts.slice(i).map(([s,d,c])=>[s+17640,d,c+cc+1-counter])]);
  }
  expect(verifiedTimeline(mapped,parse(parts))).toEqual([{start:12,length:-25.76}]);
  for (const i of [1,2,3,4]) {
    const live = insert(i);
    const marks=verifiedTimeline(mapped,live);
    expect(marks).toHaveLength(2);
    for (const at of [1,6,11,13,18,24]) {
      const stored=programTime(at,mapped.edits);
      const shifted=at+(at>parts[i][0]/1000 ? 17.64 : 0);
      expect(sourceTime(stored,marks)).toBeCloseTo(shifted,3);
      expect(programTime(shifted,marks)).toBeCloseTo(stored,3);
    }
    expect(verifiedTimeline({...mapped,extraMs:undefined},live)).toBeUndefined();
    expect(verifiedTimeline({...mapped,extraMs:17641},live)).toBeUndefined();
    const at = parts[i][0] / 1000;
    for (const edit of [{start:at,length:-1},{start:at-.25,length:1}]) {
      expect(verifiedTimeline({...mapped,edits:[edit]},live)).toBeUndefined();
    }
    for (const j of [i-1,i,i+6]) {
      expect(verifiedTimeline(mapped,live.map((p,k)=>k===j ? {...p,gap:true} : p))).toBeUndefined();
    }
    for(const [j,what] of [[0,{duration:4.99}],[i,{cc:1}],[i+2,{start:0}],
      [i+3,{cc:6}],[i+5,{duration:.639}],[i+6,{cc:2}],[live.length-1,{duration:4.999}]] as const) {
      const other=live.map((p,k)=>k===j ? {...p,...what} : p);
      expect(verifiedTimeline(mapped,other)).toBeUndefined();
    }
  }
  for (const extraMs of [-10,0,NaN,1.5,60001]) expect(read({...row,extraMs})).toBeUndefined();
  const repeated=parse([[0,3000,0],[3000,1000,1],[4000,2000,1],[6000,1000,2],[7000,2000,2],[9000,4000,3]]);
  expect(verifiedTimeline({
    parts:[[0,3000,0],[3000,1000,1],[4000,2000,1],[6000,4000,2]],edits:[],extraMs:3000,
  },repeated)).toBeUndefined();
});
test("同一话的两个发行版在不同位置断开，换线和续播保留旧进度", () => {
  const parts = [[0,10000,0],[10000,9000,1],[19000,11000,1],[30000,10000,2]];
  const row = {slug:"bgm-2166",key:"302",entry:sha(url),parts,cuts:[[10000,-25760],[30000,8000]]};
  const index = readLineTimings([row]);
  const read = (slug=row.slug, key=row.key, source=line) => timedLines(slug,key,[source],index)[0].timing;
  const mapped = read()!;
  const fragments = parts.map(([start,duration,cc])=>({start:start/1000,duration:duration/1000,cc}));
  const marks = verifiedTimeline(mapped,fragments);
  expect(marks).toHaveLength(2);
  for (const [video,stored] of [[5,5],[23,48.76],[39,56.76]]) {
    expect(programTime(video,marks)).toBeCloseTo(stored,3);
    expect(sourceTime(stored,marks)).toBeCloseTo(video,3);
  }
  expect(sourceTime(20,marks)).toBe(10);
  expect(programTime(33,marks)).toBeCloseTo(55.76,3);
  expect(sourceTime(60,marks,40)).toBe(39);
  expect(read("bgm-2167")).toBeUndefined();
  expect(read(row.slug,"303")).toBeUndefined();
  expect(read(row.slug,row.key,{...line,manifest:url+"?other"})).toBeUndefined();
  expect(read(row.slug,row.key,{...line,quality:"MP4"})).toBeUndefined();
  expect(timedLines(row.slug,row.key,[{...line,timing:mapped}],new Map())[0].timing).toBeUndefined();
  expect(verifiedTimeline(mapped,fragments.slice(1))).toBeUndefined();
  for (const changed of [{start:10.01},{duration:8.9},{cc:0}]) {
    const other = fragments.map((part,i)=>i===1 ? {...part,...changed} : part);
    expect(verifiedTimeline(mapped,other)).toBeUndefined();
  }
  expect(readLineTimings([row,row,row]).size).toBe(0);
  for (const change of [
    {key:"0302"},{entry:sha(url).slice(1)},{parts:[[0,5000,0],[7000,5000,1]]},
    {parts:[[0,40000,0],[40000,5000,2]]},{cuts:[[10000,0]]},{cuts:[[12000,5000],[15000,-100]]},
    {cuts:[[10000,5000],[10000,-5000]]},{cuts:[[30000,11000]]},{cuts:[[40000,-2000]]},
    {cuts:[[10000,NaN]]},{cuts:[[20000,1],[15000,300]]},
  ]) expect(readLineTimings([{...row,...change}]).size).toBe(0);
});
test("整话按核验后的清单计算进度，保留原目录时长及其他集的选线偏好", () => {
  const body = "#EXTM3U\n#EXTINF:1503.125,\na.ts\n#EXT-X-DISCONTINUITY\n#EXTINF:1545.1,\nb.ts\n#EXT-X-ENDLIST\n";
  const row = {slug:"bgm-899", key:"52", checksum:sha(body), baseline:1500, ms:3048225, parts:2};
  const path = "/media/editions/" + row.checksum + ".m3u8";
  const index = readPrograms([row], file => {
    expect(file).toBe("./build/client" + path);
    return body;
  });
  const ep = {episode_key:"52", duration_seconds:1500, label:"52", title:"测试", thumbnail:"", synopsis:""};
  const old = {...line, id:2, manifest:"https://last.example/1.m3u8"};
  const full = {...line, manifest:"https://anime.saop.cc" + path};
  const sources = editionLines(row.slug, row.key, [full, old], undefined, index);
  const watch = {key:ep.episode_key, lines:sources};
  const actual = programEpisodes(row.slug, [ep], watch, index)[0];
  expect(actual.duration_seconds).toBe(3048);
  expect(ep.duration_seconds).toBe(1500);
  expect(programEpisodes(row.slug, [ep], undefined, index)[0]).toEqual(actual);
  expect(programEpisodes("bgm-898", [ep], watch, index)[0]).toBe(ep);
  expect(programEpisodes(row.slug, [ep], {...watch,lines:[old]}, index)[0]).toBe(ep);
  expect(programEpisodes(row.slug, [{...ep,duration_seconds:1600}], watch, index)[0].duration_seconds).toBe(1600);
  expect(programEpisodes(row.slug, [{...ep,episode_key:"51"}], watch, index)[0].duration_seconds).toBe(1500);
  expect(1800 / actual.duration_seconds).toBeCloseTo(.59, 2);
  recordLine(old, false);
  try {
    expect(nextLine([full, old])).toBe(1);
    expect(nextLine(sources)).toBe(0);
    expect(nextLine(sources,new Set([0]))).toBe(1);
    recordLine(sources[0], true);
    expect(nextLine(sources)).toBe(1);
  } finally {
    recordLine(sources[0], false);
    recordLine(old, false);
  }
  expect(editionLines(row.slug,"53",[full],undefined,index)).toEqual([full]);
  expect(editionLines(row.slug,"52",[old],undefined,index)).toEqual([old]);
  expect(readPrograms([row,row],()=>body).size).toBe(0);
  expect(readPrograms([row],()=>body+"\n").size).toBe(0);
  expect(readPrograms([row],()=>{throw new Error("missing");}).size).toBe(0);
  for (const bad of [{key:"0"},{parts:3},{ms:2000},{checksum:"../a"},{slug:"bgm-899/52"}])
    expect(readPrograms([{...row,...bad}],()=>body).size).toBe(0);
});
test("索引同时绑定作品、分集和原始入口，找不到时保留单段原线路", () => {
  const has = (p: unknown) => p === "./build/client" + path;
  const lookup = (slug:string, key:string, manifest:string) =>
    editionLines(slug, key, [{...line, manifest}], has)[0].manifest;
  expect(lookup("bgm-18692","23",url)).toBe(path);
  expect(lookup("bgm-18692","22",url)).toBe(url);
  expect(lookup("bgm-899","23",url)).toBe(url);
  expect(lookup("bgm-18692","23",url+"?x")).toBe(url+"?x");
  expect(editionLines("bgm-18692","23",[line],()=>false)).toEqual([line]);
  for (const bad of [path+"x", path+"?url=x", path.slice(1), path.replace("editions","..")])
    expect(editionPath.test(bad)).toBeFalse();
  expect(editionPath.test(path)).toBeTrue();
});
test("复核版打包保留跨段标记，只允许指定 CDN 的无签名 TS", () => {
  const site = "https://anime.example";
  const parent = site + path;
  const a = "https://vip.lz-cdn17.com/vod/1/hls/00000000000000001.ts";
  const b = a.replace("01.ts","02.ts");
  const text = ["#EXTM3U","#EXTINF:4,",a,"#EXT-X-DISCONTINUITY","#EXTINF:4,",b,"#EXT-X-ENDLIST"].join("\n");
  const previous = Object.getOwnPropertyDescriptor(globalThis,"location");
  try {
    Object.defineProperty(globalThis,"location",{configurable:true,value:new URL(site)});
    const list=readList(text,parent);
    expect(list.files).toEqual([a,b]);
    expect(list.index).toContain("#EXT-X-DISCONTINUITY");
    for (const host of ["vip1.lz-cdn.com","lzcdnv8.com"]) {
      const multi = text.replaceAll("vip.lz-cdn17.com",host);
      expect(readList(multi,parent).files).toHaveLength(2);
      for (const bad of [host+".invalid","other."+host,host+"/..",host+":8080"])
        expect(()=>readList(multi.replaceAll(host,bad),parent)).toThrow();
      expect(()=>readList(multi,parent+"?mode=1")).toThrow();
      expect(()=>readList(multi.replace("01.ts","01.ts?key"),parent)).toThrow();
    }
    for (const bad of [a+"?token",a.replace("vip.","not."),a.replace("https:","http:"),a.replace("01.ts","01.txt")])
      expect(()=>readList(text.replace(a,bad),parent)).toThrow();
    expect(()=>readList(text,site+"/media/other.m3u8")).toThrow();
    expect(()=>readList(text,"https://foreign.example"+path)).toThrow();
    const base = "https://cdn4.ryplay4.com/20260101/10000_0123abcd/1000k/hls/";
    const first = base+"0".repeat(32)+".ts", last = base+"a".repeat(32)+".ts";
    const reviewed = text.replace(a,first).replace(b,last);
    const archive = readList(reviewed,parent);
    expect(archive.files).toEqual([first,last]);
    expect(archive.index).toContain("#EXT-X-DISCONTINUITY");
    expect(archive.index).not.toContain("https:");
    for (const bad of [first+"?t=1", first+"#x", first.replace("cdn4","cdn3"), first.replace("com/","com:8443/"),
      first.replace("1000k/hls","1000k/../hls"), first.replace("hls/","hls/%2f"), first.replace("hls/","hls/a"),
      first.replace("10000_","1000_"), first.replace("abcd","ABCD"), first.replace("https:","http:")]) {
      expect(()=>readList(reviewed.replace(first,bad),parent)).toThrow();
    }
    for (const bad of [site+"/media/other.m3u8",parent+"?a",parent+"#b",parent.replace("//","//a@"),
      parent.replace("editions","chapters"),"https://foreign.example"+path]) {
      expect(()=>readList(reviewed,bad)).toThrow();
    }
  } finally {
    if (previous) Object.defineProperty(globalThis,"location",previous);
    else Reflect.deleteProperty(globalThis,"location");
  }
});
test("跨版续播按节目时间换算，旧版、其他站点和不匹配的分片保持不变", () => {
  const url = "https://vip.dytt-hot.com/123/index.m3u8";
  let cursor=1.536;
  const parts=Array.from({length:120},(_,i)=>{
    const duration=[5.567,2.933,5.7,3.333,1.533][i-74] ?? 4;
    const f={start:cursor,duration,cc:i<74?0:i<79?1:2};
    cursor+=duration;
    return f;
  });
  const shift=timeline("bgm-40388","75",url,parts);
  expect(shift?.[0].start).toBeCloseTo(297.536,3);
  expect(sourceTime(10,shift)).toBe(10);
  expect(programTime(310,shift)).toBeCloseTo(297.536,3);
  expect(sourceTime(400,shift)).toBeCloseTo(419.066,3);
  expect(programTime(sourceTime(600,shift),shift)).toBeCloseTo(600);
  expect(timeline("bgm-899","75",url,parts)).toBeUndefined();
  expect(timeline("bgm-40388","75",url.replace("dytt-hot","other"),parts)).toBeUndefined();
  expect(timeline("bgm-40388","75",url,parts.slice(0,78))).toBeUndefined();
  parts[76].duration=5.701;
  expect(timeline("bgm-40388","75",url,parts)).toBeUndefined();
  expect(programTime(600)).toBe(600);
});

test("分段多次偏移在各自边界累计，片中换线和续播互逆", () => {
  const url = "https://bfikuncdn.com/test/index.m3u8";
  const list: {start:number; duration:number; cc:number}[] = [];
  let cc=0, cursor=0;
  const add = (duration:number)=>{
    list.push({start:cursor,duration,cc});
    cursor+=duration;
  };
  for (const [index, start] of [[87,175.902],[430,866.311],[673,1357.218]] as const) {
    const duration = (start-cursor)/(index-list.length);
    while (list.length<index) add(duration);
    cc++;
    [3,3,5,3,3,.64].forEach(add);
    cc++;
  }
  const marks=timeline("bgm-36359","83",url,list);
  expect(marks).toHaveLength(3);
  for (const [program, source] of [[134,134],[456,473.64],[984,1019.28],[1321,1356.28]]) {
    expect(sourceTime(program,marks)).toBeCloseTo(source,3);
    expect(programTime(source,marks)).toBeCloseTo(program,3);
  }
  expect(programTime(180,marks)).toBeCloseTo(175.902,3);
  expect(programTime(871,marks)).toBeCloseTo(848.671,3);
  expect(programTime(1374.858,marks)).toBeCloseTo(1321.938,3);
  expect(timeline("bgm-36359","34",url,list)).toBeUndefined();
  expect(timeline("bgm-36359","83",url.replace(".com/",".com.invalid/"),list)).toBeUndefined();
  expect(timeline("bgm-36359","83",url,list.slice(0,-1))).toBeUndefined();
  list[431].duration+=.001;
  expect(timeline("bgm-36359","83",url,list)).toBeUndefined();
});

test("鲁邦第 34 集只匹配完整的片中九段清单", () => {
  const url = "https://s1.bfllvip.com/test/index.m3u8";
  let cursor=0;
  const parts=Array.from({length:1330},(_,i)=>{
    const cc=i<660?0:i<669?1:2;
    const duration=cc===0?660.68/660:cc===2?661.16/661:i===668?1.76:3;
    const f={start:cursor,duration,cc};
    cursor+=duration;
    return f;
  });
  const marks=timeline("bgm-36359","34",url,parts);
  expect(sourceTime(456,marks)).toBe(456);
  expect(sourceTime(984,marks)).toBeCloseTo(1009.76,3);
  expect(programTime(1009.76,marks)).toBeCloseTo(984,3);
  parts[669].cc=1;
  expect(timeline("bgm-36359","34",url,parts)).toBeUndefined();
});

test("短版按实际转场与原版互换，原版删节处和片尾不跳回开头", () => {
  const url = "https://v.cdnlz19.com/example/index.m3u8";
  const insert = [6,3,3,3,3,6,1.76];
  for (const [episode,count,first,end,index,start,early,mid,late] of [
    [118,342,5,1373.371,71,301.667,73,47.24,73.14],
    [121,342,5.556,1374.816,74,305.5,96.5,70.74,70.74],
    [154,344,5.389,1393.982,72,303.444,84,58.24,50.44],
    [155,338,7.722,1359.982,69,302.611,96.1,70.34,82.44],
    [167,343,5.056,1371.927,75,303,90.9,65.14,71.34],
  ]) {
    let clock = 0;
    const parts = Array.from({length:count},(_,i)=>{
      const cc = i<index ? 0 : i<index+7 ? 1 : 2;
      const duration = i===0 ? first : cc===0 ? (start-first)/(index-1)
        : cc===1 ? insert[i-index] : (end-start-25.76)/(count-index-7);
      const part = {cc,start:clock,duration};
      clock+=duration;
      return part;
    });
    const lookup = (source=url,ep=String(episode))=>timeline("bgm-2166",ep,source,parts);
    const marks = lookup();
    expect(marks).toBeDefined();
    for (const [at,delta] of [[173,early],[456,mid],[984,late]]) {
      expect(programTime(at,marks)).toBeCloseTo(at+delta,3);
      expect(sourceTime(at+delta,marks)).toBeCloseTo(at,3);
    }
    expect(sourceTime(0,marks)).toBe(0);
    expect(sourceTime(32,marks)).toBe(0);
    expect(programTime(start+13,marks)).toBeCloseTo(start+early,3);
    expect(sourceTime(1503,marks,end)).toBeCloseTo(end-1,3);
    if (episode===118) {
      expect(sourceTime(727,marks)).toBeCloseTo(673.6,3);
      expect(programTime(800,marks)).toBeCloseTo(858.64,3);
    }
    if (episode===154) expect(programTime(664,marks)).toBeCloseTo(718.54,3);
    expect(lookup(url, "126")).toBeUndefined();
    expect(lookup(url.replace(".com/",".com.invalid/"))).toBeUndefined();
    parts[count-1].duration+=.1;
    expect(lookup()).toBeUndefined();
    parts[count-1].duration-=.1;
    parts[index+2].cc=2;
    expect(lookup()).toBeUndefined();
  }
});
