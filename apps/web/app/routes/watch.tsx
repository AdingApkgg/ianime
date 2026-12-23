import { lazy, Suspense, useEffect, useState } from "react";
import { Link, redirect, useNavigate } from "react-router";
import { ChevronLeft, ListVideo, SkipForward } from "lucide-react";
import { EpisodeLink, Follow } from "../components/catalog";
import { OnDemand } from "../components/on-demand";
import { detail, lines, pending } from "../lib/api.server";
import { watchPath } from "../lib/library";
import type { Route } from "./+types/watch";

const Player = lazy(() => import("../components/player"));

export async function loader({ params }: Route.LoaderArgs) {
  const indexed = pending(params.slug).catch((): string[] => []);
  const [data, sources] = await Promise.all([detail(params.slug), lines(params.slug, params.key)]).catch(async err => {
    if (err instanceof Response && err.status === 404 && (await indexed).includes(params.key))
      throw redirect("/anime/" + encodeURIComponent(params.slug));
    throw err;
  });
  const index = data.episodes.findIndex(ep => ep.episode_key === params.key);
  if (index < 0 || sources.length === 0) throw new Response(null, { status: 404 });
  const live = new Set(data.episodes.map(e => e.episode_key));
  return { ...data, index, sources, keys:(await indexed).filter(key => !live.has(key)) };
}
export const meta = ({loaderData}: Route.MetaArgs) => [
  {title: loaderData ? loaderData.series.title + " " + loaderData.episodes[loaderData.index].label + " · iAnime" : "iAnime"},
];

export default function Watch({loaderData}: Route.ComponentProps) {
  const {series, episodes, index, sources, keys} = loaderData;
  const [mounted, setMounted] = useState(false);
  const [auto, setAuto] = useState(true);
  const navigate = useNavigate();
  useEffect(() => setMounted(true), []);
  const ep = episodes[index];
  const next = episodes[index+1];
  const adjacent = next && Number(next.episode_key) === Number(ep.episode_key) + 1;
  const nextPath = next && watchPath(series.slug, next.episode_key);
  const poster = <img alt="" className="screen" src={ep.thumbnail} />;
  return <div className="wrap theater">
    <Link to={"/anime/" + series.slug} className="back"><ChevronLeft size={18} />{series.title}</Link>
    <div className="watch-grid">
      <section className="min-w-0">
        <Suspense fallback={poster}>
          {mounted ? <Player key={watchPath(series.slug, ep.episode_key)}
            episode={ep} slug={series.slug} lines={sources}
            onEnd={() => { if (auto && nextPath && adjacent) navigate(nextPath); }}
          /> : poster}
        </Suspense>
        <div className="watch-title">
          <h1>{ep.label} · {ep.title}</h1>
          <Follow slug={series.slug}/>
        </div>
        <p>{ep.synopsis}</p>
        {series.credit && <div className="credits"><a href={series.homepage ?? undefined}>{series.credit}</a>
          {series.license_url && <a href={series.license_url}>原作许可</a>}
          {sources[0].origin && <a href={sources[0].origin}>来源</a>}
        </div>}
      </section>
      <aside>
        <div className="section-title"><ListVideo size={20}/><h2>选集</h2>
          <span className="ml-auto text-sm text-slate-400">已收录 {episodes.length} 集</span>
        </div>
        {episodes.map(e => <EpisodeLink key={e.episode_key} ep={e} slug={series.slug} active={e === ep}/>)}
        <div className="between">
          <label><input type="checkbox" checked={auto} onChange={e=>setAuto(e.target.checked)} /> 自动连播</label>
          {nextPath && <Link to={nextPath}>{adjacent ? "下一集" : "跳到"+next.label} <SkipForward size={15}/></Link>}
        </div>
        <OnDemand key={watchPath(series.slug, ep.episode_key)} slug={series.slug} keys={keys}/>
      </aside>
    </div>
  </div>;
}
