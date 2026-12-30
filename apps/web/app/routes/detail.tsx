import {Crumbs} from "../components/discovery";
import type { Route } from "./+types/detail";
import { Link } from "react-router";
import { ExternalLink, ListVideo, Play } from "lucide-react";
import { detail, pending } from "../lib/api.server";
import { programEpisodes } from "../lib/edition.server";
import {playPath} from "../lib/urls";
import { slugFor, subject } from "../lib/popular.server";
import { officialVideos } from "../lib/official";
import { resumeEpisode, useLibrary } from "../lib/library";
import { EpisodePicker, Related, SeriesExtras, SeriesInfo } from "../components/catalog";
import { DemandScope, ResolveButton } from "../components/on-demand";

export async function loader({params}: Route.LoaderArgs) {
  const slug = slugFor(params.slug);
  const row = subject(slug);
  let offline=false;
  const [data, indexed] = await Promise.all([
    detail(slug).catch(err => {
      if (!row || !(err instanceof Response) || (err.status!==404 && err.status<500)) throw err;
      offline=err.status>=500;
      return null;
    }),
    pending(slug).catch(() => []),
  ]);
  if (data) data.episodes = programEpisodes(slug, data.episodes);
  if (row && data) {
    for (const ep of data.episodes) {
      if (ep.thumbnail===data.series.artwork || ep.thumbnail.startsWith("https://api.bgm.tv/")) ep.thumbnail=row.poster;
    }
  }
  const live = new Set(data?.episodes.map(e => e.episode_key));
  const keys = indexed.filter(key => !live.has(key));
  return {slug, data, row, keys, offline, official:row ? officialVideos(row) : null};
}
export const meta = ({loaderData}: Route.MetaArgs) => [
  {title: (loaderData?.row?.title ?? loaderData?.data?.series.title ?? "番剧详情") + " · iAnime"},
  {name: "description", content: loaderData?.row?.synopsis || loaderData?.data?.series.synopsis},
];

export default function Anime({loaderData:{slug,row,data,keys,offline,official}}: Route.ComponentProps) {
  const episodes = data?.episodes ?? [];
  const series = data?.series;
  const last = useLibrary().history[slug];
  const {key,resume} = resumeEpisode(episodes.filter(e=>!e.manualOnly).map(e=>e.episode_key),last,offline ? [] : keys);
  const target = episodes.find(e=>e.episode_key===key);
  return <div className="wrap front anime-detail">
    <Crumbs parent={["/library","番剧库"]} title={row?.title || series?.title || slug}/>
    <DemandScope key={slug} slug={slug} position={row?.position}>
      <SeriesInfo slug={slug} row={row} series={series} pending={offline?null:keys.length}
        manual={episodes.filter(e=>e.manualOnly).length}>
        {target ? <Link className="primary" to={playPath(row ?? {slug},target.episode_key)}>
          <Play size={17} fill="currentColor"/>{resume ? "继续观看 · "+target.label : key==="1" ? "立即播放" : "播放 · "+target.label}
        </Link> : key ? <ResolveButton episode={key}/> :
          !offline && (episodes.length || keys.length) ? <a className="primary" href="#episodes">
            <ListVideo size={18}/>{episodes.length ? "选择剧集" : "选集解析"}
          </a> : official && <a className="primary" href="#official"><ExternalLink size={17}/>官方观看入口</a>}
      </SeriesInfo>
      {!offline && <EpisodePicker position={row?.position} slug={slug} episodes={episodes} pending={keys} resume={key}/>}
    </DemandScope>
    <SeriesExtras official={official} synopsis={row?.synopsis || series?.synopsis} empty={!offline && !episodes.length && !keys.length}/>
    <Related row={row}/>
    {series?.credit && <div className="credits"><a href={series.homepage ?? undefined}>{series.credit}</a>
      {series.license_url && <a href={series.license_url}>原作许可</a>}</div>}
  </div>;
}
