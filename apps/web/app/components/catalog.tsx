import { Bookmark, BookmarkCheck, ChevronRight, Play, ListVideo, ArrowDownUp } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { clock, toggle, useLibrary, watchPath, type Detail, type Episode, type Series } from "../lib/library";

export function updateLabel(series: Series) {
  const total = series.total_episodes;
  if (total && total === series.episode_count && series.latest_episode === total) return "全 " + total + " 集";
  const gap = series.latest_episode !== series.episode_count ? " · 已收录 " + series.episode_count + " 集" : "";
  return "更新至第 " + series.latest_episode + " 集" + gap;
}

export function airing(series: Series) {
  if (!series.next_air_at) return null;
  const next = new Date(series.next_air_at * 1000);
  return "预计放送 " + new Intl.DateTimeFormat("zh-CN",{
    timeZone:"Asia/Shanghai", month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit",hourCycle:"h23"
  }).format(next) + "（北京时间）";
}

export function Follow({ slug }: {slug: string}) {
  const followed = useLibrary().follows.includes(slug);
  return <button className="secondary" onClick={() => toggle(slug)} aria-pressed={followed}>
    {followed ? <BookmarkCheck size={18}/> : <Bookmark size={18}/>}
    {followed ? "已追番" : "追番"}
  </button>;
}

export function EpisodeLink({ slug, ep, active }: { slug: string; ep: Episode; active?: boolean }) {
  const path = watchPath(slug, ep.episode_key);
  const record = useLibrary().episodes[path];
  return <Link className="episode group" to={path} aria-current={active ? "page" : undefined}>
    <div className="thumb">
      <img src={ep.thumbnail} alt="" />
      <span>{clock(ep.duration_seconds)}</span>
      {record && <div className="progress" style={{width: (record.ended ? 100 :
        Math.min(100, record.time / ep.duration_seconds * 100)) + "%"}} />}
    </div>
    <div className="ep-body">
      <small>{ep.label}{active ? " · 正在播放" : record?.ended ? " · 已看完" : ""}</small>
      <h3>{ep.title}</h3><p>{ep.synopsis}</p>
    </div>
  </Link>;
}

export function Showcase({ data, home = false, children }: {data: Detail; home?: boolean; children?:ReactNode}) {
  const { series, episodes } = data;
  const [reverse, setReverse] = useState(false);
  const last = useLibrary().history[series.slug];
  const pos = episodes.findIndex(ep => ep.episode_key === last?.key);
  const target = pos < 0 ? episodes[0] : last?.ended ? episodes[pos+1] || episodes[0] : episodes[pos];
  const resume = pos >= 0 && (!last?.ended || !!episodes[pos+1]);
  const ordered = reverse ? [...episodes].reverse() : episodes;
  return <>
    <section className="hero">
      <img className="hero-art" alt="" fetchPriority="high" src={series.artwork} />
      <div className="wrap hero-body">
        <div className="eyebrow"><span />{home ? "本期精选" : "番剧详情"}</div>
        <h1>{home ? <Link to={"/anime/" + series.slug}>{series.title}</Link> : series.title}</h1>
        <div className="meta">
          <span>{series.year}</span><span>{updateLabel(series)}</span>
          {series.tags.map(tag => <Link key={tag} to={"/library?q=" + encodeURIComponent(tag)}>{tag}</Link>)}
        </div>
        <p>{series.synopsis}{series.next_air_at && <><br/>{airing(series)}</>}</p>
        <div className="flex items-center gap-3">
          <Link to={watchPath(series.slug, target.episode_key)} className="primary">
            <Play fill="currentColor" size={18}/>{resume ? "继续观看 · " + target.label : "立即播放"}
          </Link>
          <Follow slug={series.slug} />
        </div>
      </div>
    </section>
    {children}
    <section className="wrap listing">
      <div className="section-title"><ListVideo size={23}/><h2>剧集列表</h2>
        <button className="sort ml-auto" onClick={() => setReverse(!reverse)}>
          <ArrowDownUp size={16}/>{reverse ? "倒序" : "正序"}
        </button>
      </div>
      <div className="episodes">{(home ? ordered.slice(0,6) : ordered).map(ep =>
        <EpisodeLink key={ep.episode_key} slug={series.slug} ep={ep} />)}</div>
      {series.credit && <div className="credits"><a href={series.homepage ?? undefined}>{series.credit}</a>
        {series.license_url && <a href={series.license_url}>原作许可</a>}</div>}
      {home && <Link className="more" to={"/anime/" + series.slug}>查看番剧详情 <ChevronRight size={16}/></Link>}
    </section>
  </>;
}
