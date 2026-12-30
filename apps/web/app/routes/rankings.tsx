import {seriesPath} from "../lib/urls";
import { Link } from "react-router";
import { Trophy } from "lucide-react";
import { PageIntro } from "../components/discovery";
import { byRating,card,collection } from "../lib/popular.server";
import type { Route } from "./+types/rankings";

export async function loader({request}:Route.LoaderArgs) {
  const q=new URL(request.url).searchParams;
  const tab=q.get("t");
  const rows=(await collection()).filter(s=>s.score>0);
  const years=[...new Set(rows.flatMap(s=>s.year ? [s.year] : []))].sort((a,b)=>b-a);
  const year=years.find(y=>y===Number(q.get("year")))??years[0];
  const list=rows.filter(r=>tab==="year"?r.year===year:tab==="airing"?r.status==="airing":true);
  return {tab,year,years,offline:rows[0]?.offline,items:list.sort(byRating).slice(0,50).map(card)};
}
export const meta=()=>[{title:"日漫排行榜 · iAnime"}];
export default function Rankings({loaderData:{tab,year,years,items}}:Route.ComponentProps) {
  return <div className="wrap discovery">
    <PageIntro title="番剧排行" hint="按 Bangumi 评分选出前 50 部，分数相同的作品按评分人数排序。">
      <Link className="secondary" to="/?board=rank">Bangumi 排名</Link>
    </PageIntro>
    <div className="board-tabs rank-tabs">
      <Link to="/rankings" aria-current={tab!=="airing"&&tab!=="year"?"page":undefined}>总榜</Link>
      <Link to="/rankings?t=airing" aria-current={tab==="airing"?"page":undefined}>连载榜</Link>
      {years.length>0 && <Link to="/rankings?t=year" aria-current={tab==="year"?"page":undefined}>年度榜</Link>}
      {tab==="year" && <select aria-label="榜单年份" value={year} onChange={e=>location.assign("/rankings?t=year&year="+e.target.value)}>
        {years.map(y=><option key={y} value={y}>{y} 年</option>)}
      </select>}
    </div>
    {!items.length ? <p>本期暂无已评分的作品。<Link to="/library">浏览番剧库</Link></p> :
      [items.slice(0,3),items.slice(3)].map((group,i)=>group.length>0 && <section key={i}>
        <div className="section-title"><Trophy size={20}/><h2>{i?"更多排名":"榜单前三"}</h2></div>
        <ol className={i?"rank-rows":"podium"}>{group.map((s,j)=><li key={s.slug}>
          <Link to={seriesPath(s)}>
            <b>{String(j+1+3*i).padStart(2,"0")}</b>
            <img src={s.poster} referrerPolicy="no-referrer" loading={i?"lazy":"eager"} alt=""/>
            <div><h3>{s.title}</h3><p>{s.year ? s.year+" 年" : "年份待定"} · {s.episodes?"可看 "+s.episodes+" 集":"查看详情"}</p>
              {s.votes>0 && <small>{s.votes.toLocaleString("zh-CN")} 人评分</small>}
            </div><strong>★ {s.score.toFixed(1)}</strong>
          </Link></li>)}</ol>
      </section>)}
  </div>;
}
