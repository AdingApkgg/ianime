import type { Route } from "./+types/detail";
import { detail } from "../lib/api.server";
import { subject } from "../lib/popular.server";
import { Follow, Showcase } from "../components/catalog";
import { Link } from "react-router";
import { ExternalLink } from "lucide-react";

export async function loader({params}: Route.LoaderArgs) {
  const row = subject(params.slug);
  if (process.env.IANIME_POPULAR && !row) throw new Response(null,{status:404});
  try {
    return {data:await detail(params.slug), row};
  } catch (err) {
    if (!row || !(err instanceof Response) || err.status!==404) throw err;
    return {row,data:null};
  }
}
export const meta = ({loaderData}: Route.MetaArgs) => [
  {title: (loaderData?.row?.title ?? loaderData?.data?.series.title ?? "番剧详情") + " · iAnime"},
  {name: "description", content: loaderData?.row?.synopsis || loaderData?.data?.series.synopsis},
];
export default function Anime({loaderData:{row,data}}: Route.ComponentProps) {
  if (data) return <Showcase data={data}/>;
  return <div className="wrap front">
    <section className="featured detail">
      <img className="back" src={row.poster} alt=""/>
      <div className="copy">
        <div className="eyebrow">热门 #{row.position} · {row.favorites.toLocaleString("zh-CN")} 人收藏</div>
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
    <section className="intro"><h2>番剧简介</h2><p>{row.synopsis || "暂无简介"}</p>
      <div>暂无已验证的播放线路 <Link to="/library?play=1">查看可播番剧</Link></div>
    </section>
  </div>;
}
