import { expect, test } from "bun:test";
import { officialVideos } from "../app/lib/official";

test("外站链接只匹配完整的 Bangumi 身份", () => {
  expect(officialVideos({id:806, year:2003, slug:"bgm-806"})).toBeNull();
  expect(officialVideos({id:806, year:1963, slug:"bgm-1806"})).toBeNull();
  expect(officialVideos({id:1806, year:1963, slug:"bgm-806"})).toBeNull();
  expect(officialVideos({id:1806, year:1963, slug:"bgm-1806"})).toBeNull();
});

test("六部官方作品按已核实集数展示，单部动画不标分集", () => {
  const entries = [
    [545328,2025,12], [18252,1977,1], [10395,1995,1], [806,1963,1], [432404,2023,1], [343607,2021,1],
  ];
  const links = new Set<string>();
  for (const [id,year,count] of entries) {
    const result = officialVideos({id,year,slug:"bgm-"+id})!;
    expect(result.links).toHaveLength(count);
    const single = id===432404 || id===343607;
    if (id===545328) {
      expect(result.links[0].href).toEndWith("iHd7eWUXuLU");
      expect(result.links[11].href).toEndWith("sRljciHWdVY");
    } else if (!single) expect(result.coverage).toBe("仅第 1 话");
    result.links.forEach(({label,href},i)=>{
      expect(label).toBe(single ? "观看正片" : "第 "+(i+1)+" 话");
      expect(href).toMatch(/^https:\/\/www\.youtube\.com\/watch\?v=[A-Za-z0-9_-]{11}$/);
      links.add(href);
    });
  }
  expect(links.size).toBe(17);
});

test("会员目录不按外站章节或全系列编号生成站内分集", () => {
  const cases = [
    [48670,2012,23871,"总第 74–146 话（本季第 1–73 话）"],
    [320,2006,22231,"单部动画，平台分为 5 章"],
    [37138,2012,11560,"全 13 话"],
    [10243,2011,11158,"第一季全 12 话"],
  ] as const;
  for (const [id,year,workId,scope] of cases) {
    const row = {id,year,slug:"bgm-"+id};
    expect(officialVideos(row)).toEqual({
      platform:"d 动画商店",
      coverage:scope+" · 仅限日本地区 · 需付费会员",
      links:[{label:"查看官方目录", href:"https://animestore.docomo.ne.jp/animestore/ci_pc?workId="+workId}],
    });
    expect(officialVideos({...row, year:year-1})).toBeNull();
    expect(officialVideos({...row, slug:"other-"+id})).toBeNull();
  }
});

test("U-NEXT 只链接已核准时长的电影版本", () => {
  const films = [
    [255191,2019,"SID0050421","2019 年加长版 · 168 分钟"],
    [13498,2010,"SID0016203","2010 年剧场版 · 71 分钟"],
    [63929,1981,"SID0039463","1981 年剧场版 · 110 分钟"],
  ] as const;
  for (const [id,year,code,scope] of films) {
    expect(officialVideos({id,year,slug:"bgm-"+id})).toEqual({
      platform:"U-NEXT",
      coverage:scope+" · 仅限日本地区 · 需付费会员",
      links:[{label:"查看官方影片页", href:"https://www.video.unext.jp/title/"+code}],
    });
  }
  expect(officialVideos({id:255191, year:2016, slug:"bgm-255191"})).toBeNull();
  expect(officialVideos({id:63929, year:1981, slug:"bgm-13498"})).toBeNull();
});

test("免费首话注明外站与地区，不把后续集数算作免费", () => {
  expect(officialVideos({id:2096, year:1996, slug:"bgm-2096"})).toEqual({
    platform:"Bandai Channel",
    coverage:"仅限日本地区 · 第 1 话免费，后续需付费",
    links:[{label:"第 1 话", href:"https://www.b-ch.com/titles/2938/001"}],
  });
  expect(officialVideos({id:2096, year:1995, slug:"bgm-2096"})).toBeNull();
  for (const [id,year,video] of [[45337,2012,"Jc6nWQ5qCSs"],[321686,2021,"9PmPcxN7aO0"]] as const) {
    const entry = officialVideos({id,year,slug:"bgm-"+id})!;
    expect(entry.platform).toBe("YouTube");
    expect(entry.coverage).toContain("仅第 1 话 · 免费公开 · 部分地区可能受限");
    expect(entry.links).toEqual([{label:"第 1 话", href:"https://www.youtube.com/watch?v="+video}]);
  }
});
