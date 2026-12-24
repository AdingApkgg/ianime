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
