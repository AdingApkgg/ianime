import { Link } from "react-router";
import { useState } from "react";
import { ArrowDownUp, CalendarDays, ChevronRight, Clapperboard, Flame, Play, Trophy } from "lucide-react";
import type { Route } from "./+types/home";
import { detail } from "../lib/api.server";
import { availableBoards, card, collection, currentSeason, ranked, rankLabel, weeklyEntries } from "../lib/popular.server";
import { Follow, Showcase } from "../components/catalog";
import { BoardTabs, Posters } from "../components/posters";
import { WeeklyPanel } from "../components/weekly";
import { resumeEpisode, useLibrary, watchPath } from "../lib/library";

export async function loader({request}: Route.LoaderArgs) {
  const rows = await collection();
  if (!rows.length) return null;
  const now = Math.floor(Date.now()/1000);
  const season = currentSeason(now);
  const seasonal = rows.filter(r=>r.season===season);
  const shared = {
    season:season.slice(0,4)+" 年"+"冬春夏秋"[Number(season.at(-1))-1]+"季",
    seasonal:seasonal.slice(0,6).map(card),
  };
  if (!rows[0].id) return {...shared,demo:await detail((rows.find(r=>r.slug==="frieren") ?? rows[0]).slug)};
  const selected = new URL(request.url).searchParams.get("board");
  const board = availableBoards.find(b=>b.key===selected) ?? availableBoards.at(0);
  const top = ranked(rows,board);
  const ready = rows.filter(r=>r.live);
  const picks = [...new Set([ready.find(r=>r.slug==="frieren") ?? ready[0] ?? rows[0],
    ...seasonal.filter(r=>r.live).slice(0,2),...ready,...rows])].slice(0,5);
  const features = await Promise.all(picks.map(async s=>{
    // 精选分集是快捷入口。单部详情暂时不可用时，仍可浏览首页和进入详情重试。
    const episodesList = s.live ? await detail(s.slug).then(d=>d.episodes.map(e=>e.episode_key))
      .catch((e:unknown)=>{ if (e instanceof Response) return []; throw e; }) : [];
    return {...card(s),label:rankLabel(s),synopsis:s.synopsis,native:s.native,episodesList};
  }));
  return {...shared, features, total:top.length, ready:ready.slice(0,6).map(card),
    top:top.slice(0,12).map(card), board, boards:availableBoards, week:weeklyEntries(rows), now,
    otherBoards:availableBoards.filter(b=>b!==board).map(b=>({
      title:b.label+"榜",url:"/library?board="+b.key,items:ranked(rows,b).slice(0,5).map(card),
    })),
    scores:[...rows].filter(s=>s.score>0).sort((a,b)=>b.score-a.score).slice(0,5).map(card)};
}

export const meta = () => [{title:"iAnime · 热门日漫在线追番"},
  {name:"description",content:"查看当季日漫、每周放送表和 Bangumi 三榜，追番并接着上次的进度观看。"}];

type HomeData = NonNullable<Awaited<ReturnType<typeof loader>>>;
type Feature = Extract<HomeData,{features:unknown}>["features"][number];

function Season({season,seasonal}:Pick<HomeData,"season"|"seasonal">) {
  return seasonal.length ? <section className="seasonal">
    <div className="section-title"><CalendarDays size={22}/><h2>{season}新番</h2>
      <Link className="sort ml-auto" to="/library?season=current">全部新番 <ChevronRight size={16}/></Link>
    </div>
    <Posters items={seasonal}/>
  </section> : null;
}

function QuickEpisodes({feature:f}:{feature:Feature}) {
  const [reverse,setReverse] = useState(false);
  const library = useLibrary();
  if (!f.episodesList.length) return null;
  const keys = reverse ? [...f.episodesList].reverse() : f.episodesList;
  return <div className="quick-episodes">
    <button className="sort" onClick={()=>setReverse(!reverse)}>
      <ArrowDownUp size={15}/>{reverse ? "倒序":"正序"}
    </button>
    <div className="quick-list">
      {keys.slice(0,10).map(key=>{
        const path = watchPath(f.slug,key);
        const last = library.episodes[path];
        return <Link key={key} to={path} data-watched={last?.ended || undefined}
          aria-label={f.title+" 第 "+key+" 集"}>{key}</Link>;
      })}
    </div>
    <Link className="sort" to={"/anime/"+f.slug+"#episodes"}>选集 · {f.episodesList.length}<ChevronRight size={14}/></Link>
  </div>;
}

function Featured({features}:{features:Feature[]}) {
  const [active,setActive] = useState(0);
  const f = features[active] ?? features[0];
  const last = useLibrary().history[f.slug];
  const {key,resume} = resumeEpisode(f.episodesList,last);
  const href = "/anime/"+f.slug;
  return <section className="featured spotlight">
    <img className="back" src={f.poster} alt="" referrerPolicy="no-referrer"/>
    <div className="spotlight-main">
      <div className="copy">
        <div className="spotlight-heading">
        <div className="eyebrow"><span/> 本期精选 <i/> {f.label}</div>
        <h1><Link to={href}>{f.title}</Link></h1>
        <div className="meta">{f.score>0 && <strong>★ {f.score.toFixed(1)}</strong>}{f.year} 年
          {f.tags.map(tag=><Link key={tag} to={"/library?tag="+encodeURIComponent(tag)}>{tag}</Link>)}
        </div>
        </div>
        <p>{f.synopsis || f.native}</p>
        <div className="actions">
          <Link className="primary" to={key ? watchPath(f.slug,key) : href}>
            {key ? <><Play fill="currentColor" size={18}/>{resume ? "继续观看 · "+key:"立即播放"}</> : <>番剧详情 <ChevronRight size={18}/></>}
          </Link><Follow slug={f.slug}/>
        </div>
      </div>
      <Link className="feature-poster" to={href} aria-label={f.title}><img src={f.poster} alt="" referrerPolicy="no-referrer" fetchPriority="high"/></Link>
    </div>
    <QuickEpisodes key={f.slug} feature={f}/>
    <div className="picker" role="group" aria-label="切换精选">
      {features.map((s,i)=><button key={s.slug} aria-label={s.title}
        title={s.title} aria-pressed={s.slug===f.slug} onClick={()=>setActive(i)}>
        <img src={s.poster} alt="" referrerPolicy="no-referrer"/>
        <span>{s.title}</span>
      </button>)}
    </div>
  </section>;
}

function Ranking({items,title,url}:{items:ReturnType<typeof card>[];title:string;url:string}) {
  return <section className="score-panel">
    <div className="section-title"><Trophy size={21}/><h2>{title}</h2>
      <Link className="sort ml-auto" to={url}>查看更多 <ChevronRight size={16}/></Link>
    </div>
    {items.map((s,i)=><Link key={s.slug} to={"/anime/"+s.slug}>
      <b>{i+1}</b><img src={s.poster} loading="lazy" alt="" referrerPolicy="no-referrer"/>
      <span>{s.title}</span>{s.score>0 && <strong>★ {s.score.toFixed(1)}</strong>}
    </Link>)}
  </section>;
}

export default function Home({loaderData:data}: Route.ComponentProps) {
  if (!data) return <div className="empty">还没有已发布的番剧</div>;
  if ("demo" in data) return <Showcase data={data.demo} home>
    <div className="wrap"><Season {...data}/></div>
  </Showcase>;
  return <div className="wrap front">
    <Featured features={data.features}/>
    <div className="panels">
      <WeeklyPanel items={data.week} now={data.now}/>
      <Ranking title="高分精选" url="/library?sort=score" items={data.scores}/>
    </div>
    <Season {...data}/>
    {data.ready.length>0 && <section><div className="section-title"><Clapperboard size={22}/><h2>在线放映</h2>
      <Link className="sort ml-auto" to="/library?play=1">全部可播 <ChevronRight size={16}/></Link></div>
      <Posters items={data.ready}/></section>}
    <section><div className="section-title"><Flame size={22}/><h2>Bangumi 榜单</h2>
      <Link className="sort ml-auto" to={data.board ? "/library?board="+data.board.key : "/library"}>全部 {data.total} 部 <ChevronRight size={16}/></Link></div>
      <BoardTabs boards={data.boards} active={data.board} url={b=>"/?board="+b?.key}/>
      <Posters items={data.top} board={data.board}/></section>
    {data.otherBoards.length>0 && <div className="panels">
      {data.otherBoards.map(list=><Ranking key={list.url} {...list}/>)}
    </div>}
  </div>;
}
