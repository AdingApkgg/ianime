import {Comments} from "../components/comments";
import {Crumbs} from "../components/discovery";
import {EpisodeActions} from "../components/personal";
import { DemandScope, ResolveButton } from "../components/on-demand";
import type {DownloadState} from "../components/download";
import { lazy, Suspense, useEffect, useState } from "react";
import { Link, redirect, useNavigate } from "react-router";
import { ExternalLink, SkipBack, SkipForward } from "lucide-react";
import { EpisodePicker, Follow, Related, SeriesExtras, SeriesInfo } from "../components/catalog";
import { detail, lines, pending } from "../lib/api.server";
import { episodeWarning, programEpisodes } from "../lib/edition.server";
import {playPath, seriesPath, episodeNumber} from "../lib/urls";
import { slugFor, subject } from "../lib/popular.server";
import { officialEpisode, officialVideos } from "../lib/official";
import { adjacentEpisode, watchPath, useAccount } from "../lib/library";
import type { Route } from "./+types/watch";

const Player = lazy(() => import("../components/player"));

export async function loader({ params }: Route.LoaderArgs) {
  if (!episodeNumber.test(params.key)) throw new Response(null,{status:404});
  const slug=slugFor(params.slug);
  const row=subject(slug);
  const indexed = pending(slug).catch((): string[] => []);
  const selected = lines(slug,params.key);
  const [data, sources] = await Promise.all([
    detail(slug,{key:params.key,sources:selected}), selected,
  ]).catch(async err => {
    if (err instanceof Response && err.status === 404 && (await indexed).includes(params.key))
      throw redirect(seriesPath(row ?? {slug}));
    throw err;
  });
  const index = data.episodes.findIndex(ep => ep.episode_key === params.key);
  if (index < 0 || sources.length === 0) throw new Response(null, { status: 404 });
  data.episodes = programEpisodes(slug, data.episodes, {key: params.key, lines: sources});
  const live = new Set(data.episodes.map(e => e.episode_key));
  if (row) for (const ep of data.episodes) {
    if (ep.thumbnail===data.series.artwork || ep.thumbnail.startsWith("https://api.bgm.tv/")) ep.thumbnail=row.poster;
  }
  return { ...data, index, sources, row, official:row ? officialVideos(row) : null,
    external:row ? officialEpisode(row, params.key) : null,
    warning:episodeWarning(slug, params.key, sources),
    keys:(await indexed).filter(key => !live.has(key)) };
}
export const meta = ({loaderData}: Route.MetaArgs) => [
  {title: loaderData ? loaderData.series.title + " " + loaderData.episodes[loaderData.index].label + " · iAnime" : "iAnime"},
];

export default function Watch({loaderData}: Route.ComponentProps) {
  const {series, episodes, index, sources, keys, row, official, external, warning} = loaderData;
  const {ready}=useAccount();
  const [mounted, setMounted] = useState(false);
  const [auto, setAuto] = useState(true);
  const [mode, setMode] = useState<"episode" | "alternate" | "embed">(
    warning ? "alternate" : sources[0]?.quality === "EMBED" ? "embed" : "episode");
  const [download,setDownload] = useState<DownloadState>("stopped");
  const [deferred,setDeferred] = useState<string>();
  const navigate = useNavigate();
  useEffect(() => setMounted(true), []);
  const ep = episodes[index];
  const live = episodes.map(e=>e.episode_key);
  const previous = adjacentEpisode(live,ep.episode_key,-1);
  const next = adjacentEpisode(live,ep.episode_key,1);
  const pendingNext = adjacentEpisode(keys,ep.episode_key,1);
  const nextPath = next && playPath(row ?? series,next);
  const manual = episodes.filter(e=>e.manualOnly).map(e=>e.episode_key);
  const holdNext = !!next && manual.includes(next);
  useEffect(()=>{setDownload("stopped");setDeferred(undefined);},[series.slug,ep.episode_key]);
  useEffect(()=>{
    if (!deferred) return;
    if (!holdNext && auto && deferred===nextPath && download==="packing") return;
    setDeferred(undefined);
    if (!holdNext && auto && deferred===nextPath && download==="saved") void navigate(deferred);
  },[auto,deferred,download,nextPath,navigate,holdNext]);
  function onEnd(){
    if (!auto || !nextPath || holdNext) return;
    if (download==="packing") setDeferred(nextPath);
    else void navigate(nextPath);
  }
  const poster = <img alt="" className="screen" src={ep.thumbnail || row?.poster || series.artwork} />;
  const externalLink = external && <div className="official-links mt-3 flex flex-wrap items-center gap-2">
    <a className="secondary" href={external.href} target="_blank" rel="noopener noreferrer">
      官方外站 · {external.label} <ExternalLink size={14}/>
    </a>
    <small>{external.note}</small>
  </div>;
  return <div className="wrap theater anime-watch">
    <Crumbs parent={[seriesPath(row ?? series),series.title]} title={ep.label}/>
    <DemandScope key={watchPath(series.slug, ep.episode_key)} slug={series.slug} position={row?.position}>
    <div className="watch-grid">
      <section className="min-w-0" onPlayCapture={()=>setDeferred(undefined)}>
        {warning && <div className="episode-warning" role="note">
          <strong>本话正篇待补</strong>
          <div>{warning}旧线可手动播放，不计入本话进度。</div>
          {externalLink}
        </div>}
        <Suspense fallback={poster}>
          {mounted && ready ? <Player key={watchPath(series.slug, ep.episode_key)+(warning ? "/manual" : "")}
            episode={ep} slug={series.slug} lines={sources} manualOnly={!!warning}
            onEnd={onEnd} onMode={setMode}
          /> : poster}
        </Suspense>
        <div className="between playback-steps">
          {previous ? <Link to={playPath(row ?? series,previous)}><SkipBack size={15}/>{manual.includes(previous) ? "上集手选" : "上一集"}</Link>
            : <span aria-disabled="true"><SkipBack size={15}/>上一集</span>}
          {warning || mode !== "episode" || holdNext ? <span>手动选集</span> :
            <label><input type="checkbox" checked={auto} onChange={e=>setAuto(e.target.checked)} /> 自动连播</label>}
          {nextPath ? <Link to={nextPath}>{holdNext ? "下集手选" : "下一集"} <SkipForward size={15}/></Link>
            : pendingNext ? <ResolveButton episode={pendingNext} compact/>
              : <span aria-disabled="true">下一集 <SkipForward size={15}/></span>}
        </div>
        {deferred && download==="packing" && <small role="status">本集打包完成后自动播放下一集</small>}
        <div className="watch-title">
          <h1>{ep.label} · {ep.title}</h1>
          <Follow slug={series.slug}/>
        </div>
        <EpisodeActions lines={sources} title={warning ? series.title+"（旧线错集）" : series.title} key={watchPath(series.slug,ep.episode_key)}
          slug={series.slug} episode={ep.episode_key} onDownload={setDownload}
          embedded={mode==="embed"} packing={download==="packing"}/>
        {!warning && externalLink}
        {ep.synopsis && ep.synopsis!==series.synopsis && ep.synopsis!==row?.synopsis && <p>{ep.synopsis}</p>}
        {series.credit && <div className="credits"><a href={series.homepage ?? undefined}>{series.credit}</a>
          {series.license_url && <a href={series.license_url}>原作许可</a>}
          {sources[0].origin && <a href={sources[0].origin}>来源</a>}
        </div>}
      </section>
      <aside>
        <EpisodePicker position={row?.position} key={series.slug} slug={series.slug} episodes={episodes} current={ep.episode_key} pending={keys}/>
      </aside>
    </div>
    </DemandScope>
    <Comments back={playPath(row ?? series,ep.episode_key)} episode={watchPath(series.slug,ep.episode_key)}/>
    <div className="watch-info">
      <SeriesInfo slug={series.slug} row={row} series={series} pending={keys.length} manual={manual.length} compact/>
      <Related row={row}/>
      <SeriesExtras official={official} synopsis={row?.synopsis || series.synopsis}/>
    </div>
  </div>;
}
