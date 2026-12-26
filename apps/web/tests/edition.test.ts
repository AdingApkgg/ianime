import {expect, test} from "bun:test";
import {createHash} from "node:crypto";
import {editionLines, editionPath} from "../app/lib/edition.server";
import {insertion, programTime, sourceTime} from "../app/lib/program-time";
import {readList} from "../app/lib/archive";

const url = "https://vip.lz-cdn17.com/file/index.m3u8";
const line = {id:1, name:"一", quality:"HLS", manifest:url};
const sha = (v: string) => createHash("sha256").update(v).digest("hex");
const path = "/media/editions/" + sha("bgm-18692/23/" + sha(url)) + ".m3u8";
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
    for (const bad of [a+"?token",a.replace("vip.","not."),a.replace("https:","http:"),a.replace("01.ts","01.txt")])
      expect(()=>readList(text.replace(a,bad),parent)).toThrow();
    expect(()=>readList(text,site+"/media/other.m3u8")).toThrow();
    expect(()=>readList(text,"https://foreign.example"+path)).toThrow();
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
  const shift=insertion("bgm-40388",url,parts);
  expect(shift?.start).toBeCloseTo(297.536,3);
  expect(sourceTime(10,shift)).toBe(10);
  expect(programTime(310,shift)).toBeCloseTo(297.536,3);
  expect(sourceTime(400,shift)).toBeCloseTo(419.066,3);
  expect(programTime(sourceTime(600,shift),shift)).toBeCloseTo(600);
  expect(insertion("bgm-899",url,parts)).toBeUndefined();
  expect(insertion("bgm-40388",url.replace("dytt-hot","other"),parts)).toBeUndefined();
  expect(insertion("bgm-40388",url,parts.slice(0,78))).toBeUndefined();
  parts[76].duration=5.701;
  expect(insertion("bgm-40388",url,parts)).toBeUndefined();
  expect(programTime(600)).toBe(600);
});
