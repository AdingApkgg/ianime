import { expect, test } from "bun:test";
import { officialEpisode, officialVideos } from "../app/lib/official";
import { alternateNumber } from "../app/lib/official-number";

test("官方目录异号提示只认逐话核对的作品、章节、季内号和累计号", () => {
  const numberFor = (slug:string, number:number, chapter_id:number, key=String(number)) =>
    alternateNumber(slug,{number,chapter_id,episode_key:key});
  const family="bgm-40388", police="bgm-2166";
  expect(numberFor(police,77,432769)).toBe(78);
  expect(numberFor(police,78,432770)).toBe(77);
  expect(numberFor(police,302,432994)).toBeNull();
  expect(numberFor(family,55,1084403)).toBe(56);
  expect(numberFor(family,92,1085415)).toBe(91);
  expect(numberFor(family,93,1085417)).toBeNull();
  expect(numberFor(family,94,1085418)).toBe(92);
  expect(numberFor(family,311,1689481)).toBe(313);
  expect(numberFor(family,330,1689500)).toBe(331);
  expect(numberFor(family,77,432769)).toBeNull();
  expect(numberFor(police,78,432769)).toBeNull();
  expect(numberFor(family,55,1084403,"56")).toBeNull();
  expect(numberFor("constructor",55,1084403)).toBeNull();
});

test("分集外站同时匹配作品、年份、正篇号和已核定的合辑时间", () => {
  const row={id:40388, year:2002, slug:"bgm-40388"};
  const get=(key:string)=>officialEpisode(row,key);
  expect(get("3")?.href).toBe("https://www.youtube.com/watch?v=fTNozRP5BVM&t=2175s");
  expect(get("51")?.label).toContain("台版第 52 话");
  expect(get("51")?.href).toEndWith("u8D9tiOqAZE&t=1065s");
  expect(get("60")?.href).toEndWith("PdSc3yEb3qU&t=0s");
  expect(get("93")?.href).toStartWith("https://tv.apple.com/jp/episode/");
  expect(get("93")?.note).toContain("SP3");
  const all=Array.from({length:277},(_,i)=>get(String(i+1)));
  const timed=all.filter(item=>item?.href.startsWith("https://www.youtube.com/"));
  expect(timed).toHaveLength(29);
  expect(new Set(timed.map(item=>item?.href)).size).toBe(29);
  expect(get("66")?.href).toStartWith("https://www.primevideo.com/-/zh/detail/0JX2R1S6ZS54XGPW4OZN9TSPS0");
  expect(get("66")?.note).toMatch(/第 5 话.*第 6 话/);
  expect(all.filter(Boolean)).toHaveLength(31);
  for (const key of ["", "03", "3.0", "SP3", "15", "36", "55", "62", "066", "183"]) {
    expect(get(key)).toBeNull();
  }
  for (const change of [{slug:"bgm-4038"},{year:2015},{id:4038}]) {
    expect(officialEpisode({...row,...change},"3")).toBeNull();
    expect(officialEpisode({...row,...change},"66")).toBeNull();
    expect(officialEpisode({...row,...change},"93")).toBeNull();
  }
});

test("乌龙派出所的 Hami 话号独立核对，不能跨平台套用或推算邻集", () => {
  const row = {id:2166, year:1996, slug:"bgm-2166"};
  for (const [key, number, product] of [
    ["189",186,141640],["263",260,143003],["281",278,143014],["335",344,143843],
  ] as const) {
    const page = officialEpisode(row,key);
    expect(page?.label).toBe("Hami Video · 第 "+number+" 话");
    expect(page?.href).toBe("https://hamivideo.hinet.net/product/"+product+".do?cs=2");
    expect(page?.note).toContain("本站第 "+key+" 话");
    for (const change of [{slug:"bgm-2167"},{year:2016},{id:2167}]) {
      expect(officialEpisode({...row,...change},key)).toBeNull();
    }
  }
  expect(officialEpisode(row,"335")?.note).toContain("阿两小顽童");
  for (const key of ["186","188","190","260","262","278","280","332","334","336","344","0335","335.0"]) {
    expect(officialEpisode(row,key)).toBeNull();
  }
});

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
    [2166,1996,20622,"1996 年电视版 · 平台收录 344 话，话号与本站有差异，请按标题查找"],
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

test("我们这一家只列旧电视版官方分卷，提示按标题核对", () => {
  const row = {id:40388,year:2002,slug:"bgm-40388"};
  const entry = officialVideos(row)!;
  expect(entry.platform).toBe("d 动画商店");
  expect(entry.coverage).toContain("话号与本站有差异，请按标题查找");
  expect(entry.coverage).toContain("仅限日本地区 · 需付费会员");
  const ids = [11092,20404,22463,27469,27470,27471,27472,27473,27474,27475,27476,27477,27478];
  expect(entry.links).toEqual(ids.map((id,i)=>({
    label:"第 "+(i*26+1)+"–"+Math.min((i+1)*26,331)+" 话",
    href:"https://animestore.docomo.ne.jp/animestore/ci_pc?workId="+id,
  })));
  expect(officialVideos({...row,year:2015})).toBeNull();
  expect(officialVideos({...row,slug:"bgm-2166"})).toBeNull();
  expect(officialVideos({...row,id:2166})).toBeNull();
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
