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
] as const;

export function officialVideos(row: {id:number; year:number; slug:string}) {
  const entry = videos.find(v=>v.id===row.id && v.year===row.year && row.slug==="bgm-"+v.id);
  if (!entry) return null;
  return {
    coverage:entry.coverage,
    links:entry.ids.map((id,i)=>({
      label:entry.coverage==="单部动画" ? "观看正片" : "第 "+(i+1)+" 话",
      href:"https://www.youtube.com/watch?v="+id,
    })),
  };
}
