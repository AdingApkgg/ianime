import {expect,test} from "bun:test";
import {lookupSlug,seriesPath,playPath,redirectPath,libraryPath,publicPath} from "../app/lib/urls";

const rows=[{position:1,slug:"bgm-10380"},{position:2,slug:"frieren"},{position:3,slug:"bgm-2166"}];
const index=new Map(rows.map(row=>[row.slug,row.position]));
const target=(path:string)=>redirectPath(new URL(path,"https://example.org"),index);

test("目录短号只按原位置解析，不把其他编号当作品",()=>{
  for(const row of rows) {
    expect(lookupSlug(seriesPath(row).slice(1),rows)).toBe(row.slug);
    expect(playPath(row,"28")).toBe("/"+row.position+"/28");
  }
  for(const bad of ["0","01","4","2166","400602","-1","1.2","1/2","?","constructor/foo","1e2"]) {
    expect(lookupSlug(bad,rows)).toBeUndefined();
  }
  expect(lookupSlug("sea-train",[])).toBe("sea-train");
  expect(lookupSlug("1",[rows[2]])).toBeUndefined();
});

test("旧分享、续播与目录筛选保留查询串，单次跳转后没有第二次跳转",()=>{
  for(const [old,current] of [
    ["/anime","/"], ["/anime?tag=TV&tag=WEB","/?tag=TV&tag=WEB"],
    ["/anime/series/bgm-10380?t=1","/1?t=1"],["/anime/frieren/28?t=21","/2/28?t=21"],
    ["/anime/bgm-2166/343","/3/343"], ["/anime/series/3","/3"],
    ["/anime/2/12","/2/12"],["/anime/cast/%E7%94%B2","/cast/%E7%94%B2"],
    ["/weekly?d=3","/schedule?d=3"], ["/?tab=following","/following"],
    ["/anime?tab=likes&tag=TV","/likes?tag=TV"], ["/library?tab=history&page=3","/history?page=3"],
    ["/library?tag=TV&tag=WEB","/?tag=TV&tag=WEB"], ["/anime/sea-train/1","/sea-train/1"],
  ]) {
    expect(target(old)).toBe(current);
    expect(target(current)).toBeUndefined();
  }
  expect(publicPath("/anime/frieren/13#comments",index)).toBe("/2/13#comments");
  expect(libraryPath(new URLSearchParams("tab=likes"))).toBe("/likes");
});
test("旧路由不会吞账号、接口、资源或任意重定向地址",()=>{
  for (const p of ["/api/v1/series","/dash/anime","/online/bgm-2166/1","/anime//evil.test",
    "/anime/%2Fexample.org","/anime/2/0","/anime/bgm-2166/01","/media/x","/account","/suggest"]) {
    expect(target(p)).toBeUndefined();
  }
});
