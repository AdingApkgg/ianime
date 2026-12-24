import type { Route } from "./+types/detail";
import { detail, pending } from "../lib/api.server";
import { rankLabel, subject } from "../lib/popular.server";
import { officialVideos } from "../lib/official";
import { Follow, Showcase } from "../components/catalog";
import { OnDemand } from "../components/on-demand";
import { Link } from "react-router";
import { ExternalLink } from "lucide-react";

export async function loader({params}: Route.LoaderArgs) {
  const row = subject(params.slug);
  if (process.env.IANIME_POPULAR && !row) throw new Response(null,{status:404});
  const [data, indexed] = await Promise.all([
    detail(params.slug).catch(err => {
      if (!row || !(err instanceof Response) || err.status!==404) throw err;
      return null;
    }),
    pending(params.slug).catch(() => []),
  ]);
  const live = new Set(data?.episodes.map(e => e.episode_key));
  const keys = indexed.filter(key => !live.has(key));
  if (data) return {data, row, keys};
  if (!row) throw new Response(null, {status:404});
  return {data:null, row:{...row, label:rankLabel(row), official:officialVideos(row)}, keys};
}
export const meta = ({loaderData}: Route.MetaArgs) => [
  {title: (loaderData?.row?.title ?? loaderData?.data?.series.title ?? "番剧详情") + " · iAnime"},
  {name: "description", content: loaderData?.row?.synopsis || loaderData?.data?.series.synopsis},
];
export default function Anime({loaderData:{row,data,keys}}: Route.ComponentProps) {
  if (data) return <Showcase data={data}>
    {keys.length>0 && <div className="wrap">
      <OnDemand key={data.series.slug} slug={data.series.slug} keys={keys}/>
    </div>}
  </Showcase>;
  return <div className="wrap front">
    <section className="featured detail">
      <img className="back" src={row.poster} alt=""/>
      <div className="copy">
        <div className="eyebrow">{row.label} · {row.favorites.toLocaleString("zh-CN")} 人收藏</div>
        <h1>{row.title}</h1>
        <div className="meta"><strong>★ {row.score.toFixed(1)}</strong>{row.year} 年
          {row.tags.map(tag=><Link key={tag} to={"/library?q="+encodeURIComponent(tag)}>{tag}</Link>)}
        </div>
        <p>{row.native}</p>
        <div className="actions"><Follow slug={row.slug}/>
          <a className="secondary" href={"https://bgm.tv/subject/"+row.id}>Bangumi <ExternalLink size={16}/></a>
        </div>
      </div>
      <div className="feature-poster"><img src={row.poster} alt=""/></div>
    </section>
    <OnDemand key={row.slug} slug={row.slug} keys={keys}/>
    {row.official && <section className="on-demand">
      <div className="section-title"><ExternalLink size={21}/><h2>官方外站 · {row.official.platform}</h2></div>
      <p>{row.official.coverage} · 在新标签页打开，观看条件以官方页面为准。</p>
      <div className="mt-3 flex flex-wrap gap-2">
        {row.official.links.map(link=><a key={link.href} className="secondary" href={link.href}
          target="_blank" rel="noopener noreferrer">{link.label} <ExternalLink size={14}/></a>)}
      </div>
    </section>}
    <section className="intro"><h2>番剧简介</h2><p>{row.synopsis || "暂无简介"}</p>
      {!keys.length && <div>暂无已验证的站内播放线路 <Link to="/library?play=1">查看可播番剧</Link></div>}
    </section>
  </div>;
}
