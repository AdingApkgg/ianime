import { Link } from "react-router";
import { useState } from "react";
import { ChevronRight, Flame, Play, Clapperboard, Trophy } from "lucide-react";
import type { Route } from "./+types/home";
import { detail } from "../lib/api.server";
import { collection, card } from "../lib/popular.server";
import { Follow, Showcase } from "../components/catalog";
import { Posters } from "../components/posters";
import { useLibrary, watchPath } from "../lib/library";

export async function loader() {
  const rows = await collection();
  if (!rows.length) return null;
  if (!rows[0].id) return {demo:await detail(rows[0].slug)};
  const ready = rows.filter(r=>r.live);
  const picks = [...new Set([ready.find(r=>r.slug==="frieren") ?? rows[0],...ready,...rows])].slice(0,5);
  const features = await Promise.all(picks.map(async s=>({
    ...card(s), synopsis:s.synopsis, tags:s.tags, native:s.native,
    episodesList:s.live ? (await detail(s.slug)).episodes.map(e=>e.episode_key) : [],
  })));
  return {features, total:rows.length, ready:ready.slice(0,6).map(card), top:rows.slice(0,12).map(card),
    lists:[rows.slice(0,5), [...rows].sort((a,b)=>b.score-a.score).slice(0,5)].map(list=>list.map(card))};
}
export const meta = () => [{title:"iAnime · 热门日漫在线追番"},
  {name:"description",content:"按 Bangumi 收藏热度发现日本动画，收藏想看的番剧，接着上次的进度观看。"}];
export default function Home({loaderData:data}: Route.ComponentProps) {
  const [active,setActive] = useState(0);
  const library = useLibrary();
  if (!data) return <div className="empty">还没有已发布的番剧</div>;
  if (data.demo) return <Showcase data={data.demo} home/>;
  const f = data.features[active];
  const resume = library.history[f.slug];
  const key = resume && f.episodesList.includes(resume.key) ? resume.key : f.episodesList[0];
  const href = "/anime/"+f.slug;
  return <div className="wrap front">
    <section className="featured">
      <img className="back" src={f.poster} alt=""/>
      <div className="copy">
        <div className="eyebrow"><span/> 本期精选 <i/> 热门 #{f.position}</div>
        <h1><Link to={href}>{f.title}</Link></h1>
        <div className="meta"><strong>★ {f.score.toFixed(1)}</strong>{f.year} 年
          {f.tags.slice(0,3).map(tag=><Link key={tag} to={"/library?q="+encodeURIComponent(tag)}>{tag}</Link>)}
        </div>
        <p>{f.synopsis || f.native}</p>
        <div className="actions">
          <Link className="primary" to={key ? watchPath(f.slug,key) : href}>
            {key ? <><Play fill="currentColor" size={18}/>{resume ? "继续观看":"立即播放"}</> : <>番剧详情 <ChevronRight size={18}/></>}
          </Link><Follow slug={f.slug}/>
        </div>
      </div>
      <Link className="feature-poster" to={href} aria-label={f.title}><img src={f.poster} alt="" fetchPriority="high"/></Link>
      <div className="picker">{data.features.map((s,i)=>
        <button key={s.slug} aria-label={s.title} aria-pressed={i===active} onClick={()=>setActive(i)}/>)}</div>
    </section>
    {data.ready.length>0 && <section><div className="section-title"><Clapperboard size={22}/><h2>在线放映</h2>
      <Link className="sort ml-auto" to="/library?play=1">全部可播 <ChevronRight size={16}/></Link></div>
      <Posters items={data.ready}/></section>}
    <section><div className="section-title"><Flame size={22}/><h2>热门番剧</h2>
      <Link className="sort ml-auto" to="/library">全部 {data.total} 部 <ChevronRight size={16}/></Link></div>
      <Posters items={data.top}/></section>
    <div className="panels">{data.lists.map((rows,i)=>
      <section key={i}><div className="section-title"><Trophy size={21}/><h2>{i?"高分精选":"收藏排行"}</h2></div>
        {rows.map((s,j)=><Link key={s.slug} to={"/anime/"+s.slug}><b>{j+1}</b>
          <img src={s.poster} loading="lazy" alt=""/><span>{s.title}</span><strong>★ {s.score.toFixed(1)}</strong></Link>)}
      </section>)}</div>
  </div>;
}
