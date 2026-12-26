import {expect, test} from "bun:test";
import {createHash} from "node:crypto";
import {storyRoute, splitStories} from "../app/lib/story.server";
import {readList} from "../app/lib/archive";
import {timeline, programTime} from "../app/lib/program-time";

const sha = (s: string) => createHash("sha256").update(s).digest("hex");
const entry = "https://source.invalid/index.m3u8";
const files = [1,2,3,4].map(n=>"https://vip.dytt-hot.com/a/b/"+n+".ts");
const rows = ["#EXTM3U","#EXT-X-TARGETDURATION:5","#EXT-X-DISCONTINUITY",
  "#EXTINF:4.010,",files[0]+"?a=1","#EXTINF:3.2,",files[1],
  "#EXTINF:3.1,",files[2],"#EXT-X-DISCONTINUITY","#EXTINF:4,",files[3],"#EXT-X-ENDLIST"];
const source = rows.join("\n");
const spec = {provider:"chang",external:"1",subject:1,position:1,origin:"source.invalid",
  host:"vip.dytt-hot.com",entry:sha(entry),count:4,split:2,episodes:[1,3],paths:sha(files.join("\n")),
  timing:sha(JSON.stringify([[4010,3200,3100,4000],[0,3]]))};
const site = "https://anime.example";
const url = (n:number) => site+"/media/chapters/"+sha("bgm-1/"+n+"/"+spec.entry)+".m3u8";
const get = (n:number) => new Request(url(n));
test("同一个合辑精确拆为两个节目，不泄露下一段，不落盘签名", () => {
  const [a,b] = splitStories(spec,entry,source);
  expect(a).toContain(files[0]+"?a=1");
  expect(a).toContain(files[1]);
  expect(a).not.toContain(files[2]);
  expect(a).toContain("TARGETDURATION:5");
  expect(b).not.toContain(files[1]);
  expect(b).toContain(files[2]+"\n#EXT-X-DISCONTINUITY");
  expect(b).toContain(files[3]+"\n#EXT-X-ENDLIST");
  expect(splitStories(spec,entry,source.replace("?a=1","?a=2"))[0]).toContain("?a=2");
  const descriptor=Object.getOwnPropertyDescriptor(globalThis,"location");
  try {
    Object.defineProperty(globalThis,"location",{configurable:true,value:new URL(site)});
    const offline=readList(a,url(1));
    expect(offline.files).toEqual([files[0]+"?a=1",files[1]]);
    expect(offline.index).not.toContain("?a=");
    expect(()=>readList(a.replace("vip.","x."),url(1))).toThrow();
    expect(()=>readList(a,url(1)+"?url=test")).toThrow();
  } finally {
    if (descriptor) Object.defineProperty(globalThis,"location",descriptor);
    else Reflect.deleteProperty(globalThis,"location");
  }
});
test("清单内容、位置、时长或分片主机改变时整组拒绝", () => {
  for (const text of [source.replace(files[1],files[2]),source.replace("3.2","3.3"),
    source.replace(files[1],"https://someone@vip.dytt-hot.com/a/b/2.ts"),
    source.replace("https:","http:"),source.replace("vip.","other."),
    source.replace("#EXT-X-DISCONTINUITY\n",""),source.replace("#EXT-X-ENDLIST",""),
    ...["KEY:METHOD=AES-128","MAP","BYTERANGE:123","PART","GAP","MEDIA","DEFINE"].map(
      v=>source.replace("#EXTM3U","#EXTM3U\n#EXT-X-"+v))])
    expect(()=>splitStories(spec,entry,text)).toThrow();
  expect(()=>splitStories({...spec,split:4},entry,source)).toThrow();
});
test("仅已登记的两集可以访问，同一入口并发复用，后续重新取得签名", async () => {
  let calls=0;
  const route = storyRoute({chang:entry},async (url,options)=>{
    expect(options.redirect).toBe("manual");
    expect(options.credentials).toBe("omit");
    expect(url).toBe(entry);
    calls++;
    return new Response(source);
  },[spec]);
  for (const req of [get(2),new Request(url(1)+"?url=bad")]) expect((await route(req)).status).toBe(404);
  expect((await route(new Request(url(1),{method:"POST"}))).status).toBe(405);
  expect(calls).toBe(0);
  const [a,b] = await Promise.all([route(get(1)),route(get(3))]);
  expect(calls).toBe(1);
  expect(a.headers.get("cache-control")).toContain("no-store");
  expect(await a.text()).not.toContain(files[2]);
  expect(await b.text()).toContain(files[2]);
  await route(get(1));
  expect(calls).toBe(2);
  expect((await storyRoute({chang:entry+"x"},fetch,[spec])(get(1))).status).toBe(404);
});
test("拒绝跨域跳转、保护清单和过大响应，拒绝后不发起重试",async()=>{
  for (const make of [()=>Response.redirect("https://other.invalid/s",302),()=>new Response("",{status:403}),
    ()=>new Response("",{status:429}),()=>new Response("",{status:503}),()=>new Response("a".repeat(400001))]){
    let calls=0;
    const route=storyRoute({chang:entry},async()=>{calls++;return make()},[spec]);
    expect((await route(get(1))).status).toBe(502);
    expect((await route(get(3))).status).toBe(502);
    expect(calls).toBe(1);
  }
});
test("只跟随一次同源跳转或已知的单码率主清单",async()=>{
  for(const provider of ["dytt","chang"]){
    const route=storyRoute({[provider]:entry},async link=>{
      if (link===entry) return provider==="chang" ? Response.redirect("https://source.invalid/v.m3u8",302) :
        new Response("#EXTM3U\n#EXT-X-STREAM-INF:PROGRAM-ID=1,BANDWIDTH=1000,RESOLUTION=720x400\n/v.m3u8");
      expect(link).toBe("https://source.invalid/v.m3u8");
      return new Response(source);
    },[{...spec,provider}]);
    expect((await route(get(3))).status).toBe(200);
  }
});
test("短篇与量子版各按已核实的时差续播",()=>{
  for (const [link,start,lengths,diff] of [
    [url(1).replace(site,"https://anime.saop.cc"),74,[5567,2933,5700,3333,1533],19.066],
    ["https://v.cdnlz19.com/index.m3u8",75,[6000,3000,3000,3000,3000,6000,1760],25.76],
  ] as const) {
    let cursor=0;
    const parts=Array.from({length:100},(_,i)=>{
      const duration=(lengths[i-start]??4000)/1000;
      const result={start:cursor,duration,cc:i<start?0:i<start+lengths.length?1:2};
      cursor+=duration;
      return result;
    });
    expect(programTime(400,timeline("bgm-40388","75",link,parts))).toBeCloseTo(400-diff);
    expect(timeline("bgm-899","75",link,parts)).toBeUndefined();
    parts[start].duration+=1;
    expect(timeline("bgm-40388","75",link,parts)).toBeUndefined();
  }
});
