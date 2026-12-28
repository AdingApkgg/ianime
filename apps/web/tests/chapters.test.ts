import {expect, test} from "bun:test";
import {chapterList, readChapters} from "../app/lib/chapters";

const first = {chapter_id:11, number:29, title:"春", air_date:"2024-01-02", episode_key:"1"};
const second = {...first, chapter_id:12, number:30, title:"夏", episode_key:"2"};
const fourth = {...first, chapter_id:14, number:32, title:"冬", air_date:null, episode_key:"4"};

test("只按季内号匹配，累计号不生成站内链接，缺号不补位", () => {
  const chapters = readChapters([first, second, fourth]);
  expect(chapterList(chapters,["1","30"],["1","3","4"],false)).toEqual([
    {chapter:first, mode:"live"}, {chapter:second, mode:"missing"}, {chapter:fourth, mode:"pending"},
  ]);
  expect(chapterList(chapters,["4"],[],true).map(r=>r.chapter.number)).toEqual([32,30,29]);
  expect(chapters[0]).toEqual(first);
  expect(readChapters([])).toEqual([]);
});

test("手选入口保留原集号，不算可播，也不会被同号待验覆盖", () => {
  const rows = readChapters([first, second, fourth]);
  expect(chapterList(rows,["1","2"],["2"],false,["2"]).map(r=>r.mode))
    .toEqual(["live","manual","missing"]);
  expect(chapterList(rows,["1","2"],[],true,["2"])[1]).toEqual({chapter:second,mode:"manual"});
  expect(chapterList(rows,["1","2"],[],false)[1].mode).toBe("live");
});

test("错误或有歧义的目录不能产生可点选的章节", () => {
  for (const data of [
    0, null, {}, [null], [first, first], [second, first], [first,{...second, number:29}],
    [first,{...second, chapter_id:11}], [first,{...second, episode_key:"1"}],
    ...["", "0", 1, "SP1", "1.5", "03", "../1"].map(episode_key=>[{...first,episode_key}]),
    [{...first,chapter_id:"12"}], [{...first,air_date:"日期未知"}], [{...first,title:null}],
  ]) expect(()=>readChapters(data)).toThrow();
});
