import { expect, test } from "bun:test";
import { filterLibrary, historyPath, libraryOptions, libraryUrl, paginate } from "../app/lib/library-filters";

const current = "2026-Q4";
const base = {
  title:"甲", native:"甲原名", synopsis:"在月面修理飞船", year:2026, season:current, beginAt:103,
  tags:["科幻","冒险"], format:"TV", platforms:["A","B"], favorites:40, score:8.1, status:"airing" as const,
};
const rows = [
  base,
  {...base,title:"乙", native:"乙原名", synopsis:"", year:2018, season:"2018-Q1", beginAt:5,
    tags:["科幻"],format:"剧场版",platforms:["B"], favorites:80, score:7, status:"finished" as const,
    live:{episode_count:1,tags:["科幻","恋爱"],title:"乙别名",synopsis:"星之ＡＢＣ"}},
  {...base,title:"丙", native:"丙原名", synopsis:"", beginAt:112, tags:["恋爱"],platforms:[],
    status:"upcoming" as const,live:{episode_count:0,tags:[],title:"丙",synopsis:""}},
];
const lookup = (query:string) => filterLibrary(rows,new URLSearchParams(query),current).map(row=>row.title);

test("检索覆盖原名、简介、可播别名与全角文本",()=>{
  expect(lookup("q=月面")).toEqual(["甲"]);
  expect(lookup("q=丙原名")).toEqual(["丙"]);
  expect(lookup("q=乙别名")).toEqual(["乙"]);
  expect(lookup("q=+aBc+")).toEqual(["乙"]);
  expect(lookup("q=科幻")).toEqual(["甲","乙"]);
});

test("同一作品需包含全部标签，年份和平台可各选多个并与标签交叉",()=>{
  expect(lookup("tag=科幻&tag=恋爱&year=2018&year=2026&platform=A&platform=B")).toEqual(["乙"]);
  expect(lookup("tag=科幻&platform=A&format=剧场版")).toEqual([]);
  expect(lookup("status=finished&status=airing&format=TV&format=剧场版")).toEqual(["甲","乙"]);
  const options = libraryOptions(rows);
  expect(options.tag).toEqual(["科幻","恋爱","冒险"]);
  expect(options.platform).toEqual(["B","A"]);
  expect(options.year).toEqual(["2026","2018"]);
  expect(options.season).toEqual([current,"2018-Q1"]);
});

test("放送季度和播出状态独立于站内可播集数，默认保留失效记录",()=>{
  expect(lookup("season=current")).toEqual(["甲","丙"]);
  expect(lookup("season=2018-Q1&status=finished")).toEqual(["乙"]);
  expect(lookup("status=airing&play=1")).toEqual([]);
  expect(lookup("play=1")).toEqual(["乙"]);
  expect(lookup("tab=history")).toEqual(["甲","乙","丙"]);
});

test("默认保持榜单顺序，同分稳定，同季按开播时间排序",()=>{
  expect(lookup("sort=score")).toEqual(["甲","丙","乙"]);
  expect(lookup("sort=favorites")).toEqual(["乙","甲","丙"]);
  expect(lookup("sort=newest")).toEqual(["丙","甲","乙"]);
  expect(lookup("sort=oldest")).toEqual(["乙","甲","丙"]);
  expect(lookup("board=rank")).toEqual(["甲","乙","丙"]);
});

test("切换条件清页码并保留重复条件，清空单项不影响其他项",()=>{
  const base = new URLSearchParams("board=rank&play=1&year=2018&year=2026&page=9");
  expect(libraryUrl(base,"year","2018")).toBe("/library?board=rank&play=1&year=2026");
  expect(libraryUrl(base,"year")).toBe("/library?board=rank&play=1");
  expect(libraryUrl(base,"status","airing")).toBe("/library?board=rank&play=1&year=2018&year=2026&status=airing");
  expect(libraryUrl(base,"page","2")).toBe("/library?board=rank&play=1&year=2018&year=2026&page=2");
  expect(base.get("page")).toBe("9");
});

test("翻页限制边界，空列表和非法页码停在第一页",()=>{
  expect(paginate(rows,100,2)).toEqual({items:[rows[2]],page:2,pages:2,count:3});
  expect(paginate([],0)).toEqual({items:[],page:1,pages:1,count:0});
  expect(paginate(rows,NaN,2).items).toEqual(rows.slice(0,2));
});

test("有可用连续集数才直达历史分集，否则回到详情",()=>{
  const row = {slug:"test",episodes:12,latest:12};
  expect(historyPath(row,"3")).toBe("/anime/test/3");
  for (const key of ["0","13","../other","SP"]) expect(historyPath(row,key)).toBe("/anime/test");
  expect(historyPath({...row,episodes:5},"3")).toBe("/anime/test");
  expect(historyPath({...row,episodes:0,latest:0},"1")).toBe("/anime/test");
});
