// 仅收录已人工核对作品和集号的官方页面。外站链接不参与站内播放线路统计。
const videos = [
  {id:545328, year:2025, coverage:"日语版 · 第 1–12 话", ids:[
    "iHd7eWUXuLU", "FGtvnG98mQs", "QbfPKfEuqCY", "8F7aVVep4e8", "UqEgW4dUHuc", "ZzdzjkKl2zE",
    "uMGK0gZgJn8", "E9vs6E2mN3c", "jFQ7Oc0wdHk", "brFT20igb5w", "89s0ZihQeS8", "sRljciHWdVY",
  ]},
  {id:18252, year:1977, coverage:"仅第 1 话", ids:["UwLDSqEZbJY"]},
  {id:10395, year:1995, coverage:"仅第 1 话", ids:["7O2oqavJ5fg"]},
  {id:806, year:1963, coverage:"仅第 1 话", ids:["vpk_GfngimI"]},
  {id:432404, year:2023, coverage:"单部动画", ids:["L02aPFAhTCk"]},
  {id:343607, year:2021, coverage:"单部动画", ids:["HJKqSYK_z0w"]},
  {id:45337, year:2012, coverage:"仅第 1 话 · 免费公开 · 部分地区可能受限", ids:["Jc6nWQ5qCSs"]},
  {id:321686, year:2021, coverage:"仅第 1 话 · 免费公开 · 部分地区可能受限", ids:["9PmPcxN7aO0"]},
] as const;

// d 动画商店的目录按作品展示。平台的章节数和连续编号不写入站内分集。
const catalogs = [
  // ZEXAL 全系列从 2011 年开始，Ⅱ（バリアン編）从 2012 年的总第 74 话开始。
  {id:48670, year:2012, workId:23871, coverage:"总第 74–146 话（本季第 1–73 话）"},
  {id:320, year:2006, workId:22231, coverage:"单部动画，平台分为 5 章"},
  {id:37138, year:2012, workId:11560, coverage:"全 13 话"},
  {id:10243, year:2011, workId:11158, coverage:"第一季全 12 话"},
] as const;

// 同名电视版、原版电影与加长版有不同的作品编号。
const uNext = [
  {id:255191, year:2019, titleId:"SID0050421", coverage:"2019 年加长版 · 168 分钟"},
  {id:13498, year:2010, titleId:"SID0016203", coverage:"2010 年剧场版 · 71 分钟"},
  {id:63929, year:1981, titleId:"SID0039463", coverage:"1981 年剧场版 · 110 分钟"},
] as const;

export function officialVideos(row: {id:number; year:number; slug:string}) {
  if (row.slug!=="bgm-"+row.id) return null;
  const matches = (v: {id:number; year:number}) => v.id===row.id && v.year===row.year;
  const catalog = catalogs.find(matches);
  if (catalog) return {
    platform:"d 动画商店",
    coverage:catalog.coverage+" · 仅限日本地区 · 需付费会员",
    links:[{label:"查看官方目录", href:"https://animestore.docomo.ne.jp/animestore/ci_pc?workId="+catalog.workId}],
  };
  const film = uNext.find(matches);
  if (film) return {
    platform:"U-NEXT",
    coverage:film.coverage+" · 仅限日本地区 · 需付费会员",
    links:[{label:"查看官方影片页", href:"https://www.video.unext.jp/title/"+film.titleId}],
  };
  if (matches({id:2096, year:1996})) return {
    platform:"Bandai Channel",
    coverage:"仅限日本地区 · 第 1 话免费，后续需付费",
    links:[{label:"第 1 话", href:"https://www.b-ch.com/titles/2938/001"}],
  };
  const entry = videos.find(matches);
  if (!entry) return null;
  return {
    platform:"YouTube",
    coverage:entry.coverage,
    links:entry.ids.map((id,i)=>({
      label:entry.coverage==="单部动画" ? "观看正片" : "第 "+(i+1)+" 话",
      href:"https://www.youtube.com/watch?v="+id,
    })),
  };
}
