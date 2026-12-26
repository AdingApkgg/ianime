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
