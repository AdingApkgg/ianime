import {seriesPath,playPath,hasCatalogFilters} from "../lib/urls";
import {libraryData} from "../lib/browse.server";
import {LibraryView} from "../components/library-view";
import { PersonalRows } from "../components/personal";
import { libraryOptions } from "../lib/library-filters";
import { Link } from "react-router";
import { useEffect, useState } from "react";
import { ArrowDownUp, CalendarDays, ChevronRight, Clapperboard, Flame, Play, Trophy } from "lucide-react";
import type { Route } from "./+types/home";
import { detail } from "../lib/api.server";
import { availableBoards, byRating, card, collection, currentSeason, ranked, rankLabel, weeklyEntries } from "../lib/popular.server";
import { Follow, Showcase } from "../components/catalog";
import { BoardTabs, Posters } from "../components/posters";
import { WeeklyPanel } from "../components/weekly";
import { resumeEpisode, useLibrary, watchPath } from "../lib/library";

export async function loader({request}: Route.LoaderArgs) {
  const query=new URL(request.url).searchParams;
  if (hasCatalogFilters(query)) {
    const library=await libraryData(request);
    return {library,offline:library.offline};
  }
  return homeData(query);
}

async function homeData(query:URLSearchParams) {
  const rows = await collection();
  if (!rows.length) return null;
  const now = Math.floor(Date.now()/1000);
  const season = currentSeason(now);
  const seasonal = rows.filter(r=>r.season===season);
  const shared = {
    offline:rows[0].offline,
    season:season.slice(0,4)+" 年"+"冬春夏秋"[Number(season.at(-1))-1]+"季",
    seasonal:seasonal.slice(0,6).map(card),
  };
  if (!rows[0].id) return {...shared,demo:await detail((rows.find(r=>r.slug==="frieren") ?? rows[0]).slug)};
  const selected = query.get("panel");
  const board = availableBoards.find(b=>b.key===selected) ?? availableBoards.at(0);
  const top = ranked(rows,board);
  const ready = rows.filter(r=>r.live);
  const picks = [...new Set([ready.find(r=>r.slug==="frieren") ?? ready[0] ?? rows[0],
    ...seasonal.filter(r=>r.live).slice(0,2),...ready,...rows])].slice(0,5);
  const features = await Promise.all(picks.map(async s=>{
    // 精选分集是快捷入口。单部详情暂时不可用时，仍可浏览首页和进入详情重试。
    const episodesList = s.live ? await detail(s.slug).then(d=>d.episodes.filter(e=>!e.manualOnly).map(e=>e.episode_key))
      .catch((e:unknown)=>{ if (e instanceof Response) return []; throw e; }) : [];
    return {...card(s),label:rankLabel(s),synopsis:s.synopsis,native:s.native,episodesList};
  }));
  const options = libraryOptions(rows);
  const unique=new Set(picks.map(s=>s.slug));
  const sorted=rows.filter(s=>s.score>0).sort(byRating);
  const shelves=options.tag.filter(t=>!["漫画改","日漫","日本","动画","TV","OVA","剧场版","WEB"].includes(t))
    .slice(0,5).map(tag=>{
      const entries=sorted.filter(s=>s.tags.includes(tag) || s.live?.tags.includes(tag));
      const items=entries.filter(s=>!unique.has(s.slug)).slice(0,6);
      items.forEach(s=>unique.add(s.slug));
      return {tag,items:items.map(card),count:entries.length};
    }).filter(list=>list.items.length>0);
  const airing=rows.filter(s=>s.status==="airing");
  return {...shared, features, catalogSize:rows.length, shelves, airing:airing.slice(0,6).map(card),
    facets:{tag:options.tag.slice(0,10),year:options.year.slice(0,9),platform:options.platform.slice(0,6)},
    total:top.length, ready:ready.slice(0,6).map(card),
    top:top.slice(0,12).map(card), board, boards:availableBoards, week:weeklyEntries(rows), now,
    otherBoards:availableBoards.filter(b=>b!==board).map(b=>({
      title:b.label+"榜",url:"/?board="+b.key,items:ranked(rows,b).slice(0,5).map(card),
    })),
    scores:sorted.slice(0,3).map(card)};
}

export const meta = ({loaderData}:Route.MetaArgs) => [{title:loaderData && "library" in loaderData ? "番剧库 · iAnime" : "iAnime · 热门日漫在线追番"},
  {name:"description",content:"查看当季日漫、每周放送表和 Bangumi 三榜，追番并接着上次的进度观看。"}];

type HomeData = NonNullable<Awaited<ReturnType<typeof homeData>>>;
type Feature = Extract<HomeData,{features:unknown}>["features"][number];

function Season({season,seasonal}:Pick<HomeData,"season"|"seasonal">) {
  return seasonal.length ? <section className="seasonal">
    <div className="section-title"><CalendarDays size={22}/><h2>{season}新番</h2>
      <Link className="sort ml-auto" to="/?season=current">全部新番 <ChevronRight size={16}/></Link>
    </div>
    <Posters items={seasonal}/>
  </section> : null;
}

function QuickEpisodes({feature:f}:{feature:Feature}) {
  // 首屏链接可直接跳转，排序须等待客户端接管，防止慢网下首击被吞掉。
  const [reverse,setReverse] = useState<boolean|null>(null);
  useEffect(()=>setReverse(false),[]);
  const library = useLibrary();
  if (!f.episodesList.length) return null;
  const keys = reverse ? [...f.episodesList].reverse() : f.episodesList;
  return <div className="quick-episodes">
    <button className="sort" disabled={reverse===null} onClick={()=>setReverse(!reverse)}>
      <ArrowDownUp size={15}/>{reverse ? "倒序":"正序"}
    </button>
    <div className="quick-list">
      {keys.slice(0,10).map(key=>{
        const path = playPath(f,key);
        const last = library.episodes[watchPath(f.slug,key)];
        return <Link key={key} to={path} data-watched={last?.ended || undefined}
          aria-label={f.title+" 第 "+key+" 集"}>{key}</Link>;
      })}
    </div>
    <Link className="sort" to={seriesPath(f)+"#episodes"}>选集 · {f.episodesList.length}<ChevronRight size={14}/></Link>
  </div>;
}

function Featured({features,count}:{features:Feature[];count:number}) {
  const [active,setActive] = useState(0);
  const f = features[active] ?? features[0];
  const last = useLibrary().history[f.slug];
  const {key,resume} = resumeEpisode(f.episodesList,last);
  const href = seriesPath(f);
  return <section className="featured spotlight">
    <img className="back" src={f.poster} alt="" referrerPolicy="no-referrer"/>
    <div className="spotlight-main">
      <div className="copy">
        <div className="spotlight-heading">
          <div className="eyebrow"><b>本期精选</b>共 {count} 部番剧</div>
          <h1><Link to={href}>{f.title}</Link></h1>
          <div className="meta">{f.score>0 && <strong>★ {f.score.toFixed(1)}</strong>}{f.year ? f.year+" 年":"年份待定"}
            {f.format && <span>{f.format}</span>}{f.status==="airing" && <span>连载中</span>}
            <span>{f.label}</span>
          </div>
        </div>
        <div className="actions">
          <Link className="primary" to={key ? playPath(f,key) : href}>
            {key ? <><Play fill="currentColor" size={18}/>{resume ? "继续观看 · "+key:"立即播放"}</> : <>番剧详情 <ChevronRight size={18}/></>}
          </Link><Follow slug={f.slug}/>
          {key && <Link className="series-link" to={href}>查看详情 <ChevronRight size={15}/></Link>}
        </div>
      </div>
      <Link className="feature-poster" to={href} aria-label={f.title}><img src={f.poster} alt="" referrerPolicy="no-referrer" fetchPriority="high"/></Link>
    </div>
    <QuickEpisodes key={f.slug} feature={f}/>
    <div className="picker" role="group" aria-label="切换精选">
      {features.map((s,i)=><button key={s.slug} aria-label={s.title}
        title={s.title} aria-pressed={s.slug===f.slug} onClick={()=>setActive(i)}>
        <b>0{i+1}</b><span>{s.title}</span>
      </button>)}
    </div>
  </section>;
}

function Ranking({items,title,url}:{items:ReturnType<typeof card>[];title:string;url:string}) {
  return <section className="score-panel">
    <div className="section-title"><Trophy size={21}/><h2>{title}</h2>
      <Link className="sort ml-auto" to={url}>查看更多 <ChevronRight size={16}/></Link>
    </div>
    {items.map((s,i)=><Link key={s.slug} to={seriesPath(s)}>
      <b>{i+1}</b><img src={s.poster} loading="lazy" alt="" referrerPolicy="no-referrer"/>
      <span>{s.title}</span>{s.score>0 && <strong>★ {s.score.toFixed(1)}</strong>}
    </Link>)}
  </section>;
}

export default function Home({loaderData:data}: Route.ComponentProps) {
  if (!data) return <div className="empty">还没有已发布的番剧</div>;
  if ("library" in data) return <LibraryView data={data.library}/>;
  if ("demo" in data) return <Showcase data={data.demo} home>
    <div className="wrap"><Season {...data}/></div>
  </Showcase>;
  return <div className="wrap front">
    <Featured features={data.features} count={data.catalogSize}/>
    <PersonalRows/>
    <section className="quick-facets">
      {([["tag","标签"],["year","年份"],["platform","平台"]] as const).map(([key,label])=>
        <div key={key}><b>{label}</b>{data.facets[key].map(item=>
          <Link key={item} to={"/?"+new URLSearchParams({[key]:item})}>{item}</Link>)}</div>)}
      <div><b>状态</b><Link to="/?status=airing">连载中</Link>
        <Link to="/?status=finished">已完结</Link><Link className="more" to="/library">全部筛选 <ChevronRight size={14}/></Link></div>
    </section>
    <div className="panels">
      <WeeklyPanel items={data.week} now={data.now}/>
      <section className="home-scores">
        <div className="section-title"><Trophy size={21}/><h2>高分精选</h2>
          <Link className="sort ml-auto" to="/rankings">排行榜 <ChevronRight size={16}/></Link>
        </div>
        <div className="podium-index">{data.scores.map((s,i)=><span key={s.slug}><b>0{i+1}</b> Bangumi</span>)}</div>
        <Posters items={data.scores}/>
      </section>
    </div>
    <Season {...data}/>
    {data.airing.length>0 && <section>
      <div className="section-title"><Clapperboard size={21}/><h2>连载中</h2>
        <Link className="sort ml-auto" to="/?status=airing">更多 <ChevronRight size={16}/></Link></div>
      <Posters items={data.airing}/>
    </section>}
    {data.ready.length>0 && <section><div className="section-title"><Clapperboard size={22}/><h2>在线放映</h2>
      <Link className="sort ml-auto" to="/?play=1">全部可播 <ChevronRight size={16}/></Link></div>
      <Posters items={data.ready}/></section>}
    <section><div className="section-title"><Flame size={22}/><h2>Bangumi 榜单</h2>
      <Link className="sort ml-auto" to={data.board ? "/?board="+data.board.key : "/library"}>全部 {data.total} 部 <ChevronRight size={16}/></Link></div>
      <BoardTabs boards={data.boards} active={data.board} url={b=>"/?panel="+b?.key}/>
      <Posters items={data.top} board={data.board}/></section>
    {data.shelves.map(list=><section key={list.tag}>
      <div className="section-title"><h2>{list.tag}</h2><small>{list.count} 部</small>
        <Link className="sort ml-auto" to={"/?tag="+encodeURIComponent(list.tag)}>更多 <ChevronRight size={16}/></Link></div>
      <Posters items={list.items}/>
    </section>)}
    {data.otherBoards.length>0 && <div className="panels">
      {data.otherBoards.map(list=><Ranking key={list.url} {...list}/>)}
    </div>}
    <Link className="secondary browse-all" to="/library">浏览全部番剧 <ChevronRight size={16}/></Link>
  </div>;
}
