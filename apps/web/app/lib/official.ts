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
  {id:2166, year:1996, workId:20622, coverage:"1996 年电视版 · 平台收录 344 话，话号与本站有差异，请按标题查找"},
  // 《我们这一家》旧电视版按平台分卷展示。没有从卷号到本站话号的通用偏移。
  {id:40388, year:2002, coverage:"2002 年电视版 · 以下为平台分卷，话号与本站有差异，请按标题查找",
    volumes:[
      [11092,"1–26"], [20404,"27–52"], [22463,"53–78"], [27469,"79–104"],
      [27470,"105–130"], [27471,"131–156"], [27472,"157–182"], [27473,"183–208"],
      [27474,"209–234"], [27475,"235–260"], [27476,"261–286"], [27477,"287–312"],
      [27478,"313–331"],
    ]},
] as const;

function catalogLink(workId:number, label="查看官方目录") {
  return {label, href:"https://animestore.docomo.ne.jp/animestore/ci_pc?workId="+workId};
}

// 同名电视版、原版电影与加长版有不同的作品编号。
const uNext = [
  {id:255191, year:2019, titleId:"SID0050421", coverage:"2019 年加长版 · 168 分钟"},
  {id:13498, year:2010, titleId:"SID0016203", coverage:"2010 年剧场版 · 71 分钟"},
  {id:63929, year:1981, titleId:"SID0039463", coverage:"1981 年剧场版 · 110 分钟"},
] as const;

// 《我们这一家》旧版。日版正篇号、木棉花台版话号、官方合辑内的起点（秒）。
// 仅收两篇标题和顺序均对上的节目。平台缺播与插播不规律，不能按后一话推算。
const museFamily = [
  ["fTNozRP5BVM", [[2,2,1079],[3,3,2175],[4,4,3248],[5,5,4345],[6,6,5430]]],
  ["YtLKN6ZY_bo", [[11,11,0],[12,12,1104],[13,13,2201],[14,14,3269],
    [16,16,5429],[17,17,6486],[18,18,7532],[19,19,8587]]],
  ["L7BOjhOt39U", [[31,31,0],[32,32,1099],[33,33,2123],[34,34,3151],[35,35,4258]]],
  ["u8D9tiOqAZE", [[51,52,1065],[52,53,2128],[53,54,3269],[54,55,4411],
    [56,57,6693],[58,59,8896]]],
  ["PdSc3yEb3qU", [[60,61,0],[61,62,1141],[63,64,3426],[64,65,4570],[65,66,5713]]],
] as const;

// 只认这家平台自己的分集。其他台配发行版把《阿两小顽童》排在 332，Hami 的 332 是采草莓。
const hamiPolice = [
  ["189",186,141640,"年终奖金争夺战 5"],
  ["263",260,143003,"节能屋大赛"],
  ["281",278,143014,"大原所长迷上电玩"],
  ["335",344,143843,"阿两小顽童"],
] as const;

export function officialEpisode(row: {id:number; year:number|null; slug:string}, key:string) {
  if (row.id===2166 && row.year===1996 && row.slug==="bgm-2166") {
    const item = hamiPolice.find(([episode])=>episode===key);
    return item ? {
      label:"Hami Video · 第 "+item[1]+" 话",
      note:"《"+item[3]+"》对应本站第 "+key+" 话。地区和订阅要求以平台为准。",
      href:"https://hamivideo.hinet.net/product/"+item[2]+".do?cs=2",
    } : null;
  }
  if (row.id!==40388 || row.year!==2002 || row.slug!=="bgm-40388") return null;
  if (key==="66") return {
    label:"Prime Video · 精选集目录",
    note:"上篇《原始时代》见精选第 5 话，下篇《热情的红玫瑰》见第 6 话。部分地区无法观看。",
    href:"https://www.primevideo.com/-/zh/detail/0JX2R1S6ZS54XGPW4OZN9TSPS0?tr=jp",
  };
  if (key==="93") return {
    label:"Apple TV 日本 · 第 183 话",
    note:"本集正篇，另列的 SP3 不在其中。观看条件以日本区页面为准。",
    href:"https://tv.apple.com/jp/episode/%E3%83%A6%E3%82%B9%E3%81%AF%E3%81%A3%E3%81%8F%E3%81%97%E3%82%87%E3%82%93/umc.cmc.1938hmob87v7w0o0to7bnq7wi?showId=umc.cmc.p9o72582jxqpc9regcxv4dnt",
  };
  for (const [video, entries] of museFamily) {
    const point = entries.find(([n])=>String(n)===key);
    if (point) return {
      label:"木棉花 · 台版第 "+point[1]+" 话",
      note:"从本集起点打开 YouTube 合辑，后续按台版顺序连播。部分地区可能受限。",
      href:"https://www.youtube.com/watch?v="+video+"&t="+point[2]+"s",
    };
  }
  return null;
}

export function officialVideos(row: {id:number; year:number|null; slug:string}) {
  if (row.slug!=="bgm-"+row.id) return null;
  const matches = (v: {id:number; year:number}) => v.id===row.id && v.year===row.year;
  const catalog = catalogs.find(matches);
  if (catalog) return {
    platform:"d 动画商店",
    coverage:catalog.coverage+" · 仅限日本地区 · 需付费会员",
    links:"volumes" in catalog
      ? catalog.volumes.map(([workId,range])=>catalogLink(workId,"第 "+range+" 话"))
      : [catalogLink(catalog.workId)],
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
