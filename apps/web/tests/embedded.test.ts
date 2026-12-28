import {expect, test} from "bun:test";
import {embeddedSource, usableLines} from "../app/lib/embedded";

const first = {
  id: 1, name: "哔哩哔哩", quality: "EMBED",
  origin: "https://www.bilibili.com/video/av38091110/",
  manifest: "https://player.bilibili.com/player.html?aid=38091110&p=1&autoplay=0&danmaku=0",
};
const second = {
  ...first, id: 2, origin: "https://www.bilibili.com/video/BV17t41187ez/",
  manifest: first.manifest.replace("aid=38091110","bvid=BV17t41187ez"),
};
const hls = {id:3, name:"正片", quality:"HLS", manifest:"https://video.invalid/test.m3u8"};

test("外链播放器按复核条目和话号绑定，保留普通线路", () => {
  expect(usableLines("bgm-40388","93",[first,second,hls])).toEqual([first,hls]);
  expect(usableLines("bgm-40388","277",[first,second])).toEqual([second]);
  expect(embeddedSource("bgm-40388","277",second)?.src).toBe(second.manifest);
  expect(embeddedSource("bgm-40388","93",hls)).toBeUndefined();
  expect(usableLines("bgm-40388","093",[first])).toEqual([]);
  expect(usableLines("bgm-18692","93",[first])).toEqual([]);
});

test("接口不能指定站外页面、冒用已审地址或切到其他分 P", () => {
  for (const diff of [
    {origin:second.origin}, {origin:null}, {asset_key:"temp"},
    {manifest:first.manifest.replace(".com/",".com.invalid/")},
    {manifest:first.manifest.replace("p=1","p=2")},
    {manifest:first.manifest+"&aid=4"}, {manifest:"//example.invalid/"},
  ]) {
    expect(usableLines("bgm-40388","93",[{...first,...diff}])).toEqual([]);
  }
});

test("合集按固定 CID 和话号约束，保留同一集的直连主线", () => {
  const clip = {...first,
    origin:"https://www.bilibili.com/video/BV1Gx411U7vV/?p=26",
    manifest:"https://player.bilibili.com/player.html?bvid=BV1Gx411U7vV&cid=16558797&p=26&autoplay=0&danmaku=0",
  };
  expect(usableLines("bgm-18692","23",[hls,clip])).toEqual([hls,clip]);
  expect(embeddedSource("bgm-18692","26",clip)).toBeUndefined();
  expect(embeddedSource("bgm-40388","23",clip)).toBeUndefined();
  for (const diff of [
    {manifest:clip.manifest.replace("cid=16558797","cid=16558798")},
    {manifest:clip.manifest.replace("p=26","p=27")},
    {manifest:clip.manifest.replace("&cid=16558797","")},
    {origin:clip.origin.replace("26","23")},
  ]) expect(usableLines("bgm-18692","23",[hls,{...clip,...diff}])).toEqual([hls]);
});

test("跨发行版的整话锁定原稿件、分 P 和 CID，不能沿用站内集号", () => {
  const cases = [
    [189,"BV1pW411H7hb",8,32722587], [263,"BV1Bt411k77F",62,68312991],
    [281,"BV1Bt411k77F",80,68314889], [335,"BV1Gx411e7Pn",334,18740867],
  ] as const;
  for (const [n,id,p,cid] of cases) {
    const origin = "https://www.bilibili.com/video/"+id+"/?p="+p;
    const manifest = "https://player.bilibili.com/player.html?bvid="+id+"&cid="+cid+"&p="+p+"&autoplay=0&danmaku=0";
    const entry = {...first,origin,manifest};
    expect(embeddedSource("bgm-2166",String(n),entry)?.src).toBe(manifest);
    expect(embeddedSource("bgm-2166",String(p),entry)).toBeUndefined();
    expect(embeddedSource("bgm-40388",String(n),entry)).toBeUndefined();
    for (const diff of [{origin:origin+"0"},{manifest:manifest.replace(String(cid),String(cid+1))},
      {manifest:manifest.replace("&p="+p,"&p="+n)},{manifest:manifest.replace("&cid="+cid,"")}]) {
      expect(usableLines("bgm-2166",String(n),[hls,{...entry,...diff}])).toEqual([hls]);
    }
  }
});

test("分篇共用一条线路，只能从已核定的前篇进入", () => {
  const part = (p:number, cid:number) => ({
    src:`https://player.bilibili.com/player.html?bvid=BV1St411X7QL&cid=${cid}&p=${p}&autoplay=0&danmaku=0`,
    origin:`https://www.bilibili.com/video/BV1St411X7QL/?p=${p}`,
  });
  const a = part(22,65414481);
  const b = part(23,65414503);
  const head = {...first,manifest:a.src,origin:a.origin};
  const tail = {...second,manifest:b.src,origin:b.origin};
  expect(embeddedSource("bgm-18692","213",head)?.parts).toEqual([a,b]);
  expect(usableLines("bgm-18692","213",[head,tail])).toEqual([head]);
  expect(usableLines("bgm-18692","214",[head,tail])).toEqual([]);
  expect(usableLines("bgm-18692","213",[{...head,origin:b.origin}])).toEqual([]);
});
