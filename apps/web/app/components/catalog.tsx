import {seriesPath,playPath} from "../lib/urls";
import { Bookmark, BookmarkCheck, ChevronLeft, ChevronRight, Check, ExternalLink, Play, ListVideo, ArrowDownUp } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { clock, resumeEpisode, toggle, useAccount, useLibrary, watchPath, type Detail, type Episode, type Series } from "../lib/library";
import { statusLabels } from "../lib/library-filters";
import { timeLabel, weekdays } from "../lib/schedule";
import type { subject } from "../lib/popular.server";
import type { officialVideos } from "../lib/official";
import { alternateNumber } from "../lib/official-number";
import { chapterList, readChapters, type Chapter } from "../lib/chapters";
import { OnDemand, ResolveButton } from "./on-demand";
import "./detail.css";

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
  const {ready}=useAccount();
  const followed = useLibrary().follows.includes(slug);
  return <button className="secondary" disabled={!ready} aria-busy={!ready} onClick={() => toggle(slug)} aria-pressed={followed}>
    {followed ? <BookmarkCheck size={18}/> : <Bookmark size={18}/>}
    {followed ? "已追番" : "追番"}
  </button>;
}

export function EpisodeLink({ slug, position, ep, active, compact }: {
  slug: string; position?:number; ep: Episode; active?: boolean; compact?: boolean;
}) {
  const path = playPath({slug,position},ep.episode_key);
  const record = useLibrary().episodes[watchPath(slug, ep.episode_key)];
  if (ep.manualOnly) return <Link className={"episode ep-manual"+(compact ? " ep-number" : "")} to={path}
    aria-current={active ? "page" : undefined} aria-label={ep.label+" · 仅手选"} title={ep.title}>
    {ep.label}<small>仅手选</small>
  </Link>;
  const progress = record && <div className="progress" style={{width: (record.ended ? 100 :
    Math.min(100, record.time / ep.duration_seconds * 100)) + "%"}} />;
  if (compact) return <Link className="episode ep-number" to={path} aria-current={active ? "page" : undefined}
    title={ep.title} aria-label={ep.label+(active ? " · 正在播放" : record?.ended ? " · 已看完" : "")}>
    {active ? <Play size={12} fill="currentColor"/> : record?.ended && <Check size={13}/>}
    {ep.label}{progress}
  </Link>;
  return <Link className="episode group" to={path} aria-current={active ? "page" : undefined}>
    <div className="thumb">
      <img src={ep.thumbnail} alt="" loading="lazy" />
      <span>{clock(ep.duration_seconds)}</span>
      {progress}
    </div>
    <div className="ep-body">
      <small>{ep.label}{active ? " · 正在播放" : record?.ended ? " · 已看完" : ""}</small>
      <h3>{ep.title}</h3><p>{ep.synopsis}</p>
    </div>
  </Link>;
}

type Subject = NonNullable<ReturnType<typeof subject>>;

export function SeriesInfo({slug, row, series, pending, compact, children, manual=0}: {
  slug:string; row?:Subject; series?:Series; pending:number|null; compact?:boolean; children?:ReactNode; manual?:number;
}) {
  const title = row?.title || series?.title || slug;
  const poster = row?.poster || series?.artwork;
  const tags = [...new Set([...(row?.tags ?? []), ...(series?.tags ?? [])])].filter(t=>t!==row?.format);
  const labels = {trends:"热度",rank:"排名",collects:"收藏"};
  const ranks = (Object.keys(labels) as (keyof typeof labels)[])
    .filter(k=>row?.ranks?.[k]).map(k=>labels[k]+" #"+row?.ranks?.[k]);
  const season = row?.season?.match(/^(\d{4})-Q([1-4])$/);
  const weekday = row?.weekday && (row.status==="airing" || row.status==="upcoming") && weekdays[row.weekday-1];
  const schedule = series && row?.status!=="finished" && airing(series);
  const cast=row?.info?.cast??[];
  return <section className={"featured detail anime-sheet"+(compact ? " compact-sheet" : "")}>
    <img className="back hero-art" src={poster} alt="" referrerPolicy="no-referrer"/>
    <div className="feature-poster">
      <img src={poster} alt={title+" 海报"} fetchPriority={compact ? "low" : "high"} referrerPolicy="no-referrer"/>
    </div>
    <div className="sheet-heading">
      <div className="eyebrow"><span/>{ranks.join(" · ") || "日本动画"}</div>
      {compact ? <h2><Link to={seriesPath(row ?? {slug})}>{title}</Link></h2> : <h1>{title}</h1>}
      {row?.native && row.native!==title && <div className="native-title" lang="ja">{row.native}</div>}
    </div>
    <div className="sheet-meta">
      <div className="meta">
        {row && row.score>0 && <strong>★ {row.score.toFixed(1)}</strong>}
        {!!row?.info?.votes && <span>{row.info.votes.toLocaleString("zh-CN")} 人评分</span>}
        {season ? <Link to={"/?season="+row?.season}>{season[1]} 年 {"冬春夏秋"[Number(season[2])-1]}季</Link> :
          <span>{row?.year || series?.year ? (row?.year ?? series?.year)+" 年" : "年份待定"}</span>}
        {row?.format && <Link to={"/?format="+encodeURIComponent(row.format)}>{row.format}</Link>}
        {row?.status && <span>{statusLabels[row.status]}</span>}
        {row && row.favorites>0 && <span>{row.favorites.toLocaleString("zh-CN")} 人收藏</span>}
        <span>{series && manual ? "已收录 "+series.episode_count+" 集 · "+manual+" 集需手选" :
          series ? updateLabel(series) : pending===null ? "线路信息待刷新" : pending ? pending+" 集待验播" : "暂无站内片源"}</span>
      </div>
      <dl className="series-credits">
        {row?.info?.studio && <div><dt>制作</dt><dd>{row.info.studio}</dd></div>}
        {row?.info?.director && <div><dt>导演</dt><dd>{row.info.director}</dd></div>}
        {row?.info?.total && <div><dt>总集数</dt><dd>{row.info.total} 集</dd></div>}
        {weekday && <div><dt>放送</dt><dd>{weekday}{row?.weeklyAt && " "+timeLabel(row.weeklyAt)}（北京时间）</dd></div>}
        {cast.length>0 && <div className="credit-people"><dt>声优</dt><dd>
          {cast.slice(0,6).map(name=><Link key={name} to={"/cast/"+encodeURIComponent(name)}>{name}</Link>)}
          {cast.length>6 && <details><summary>全部 {cast.length} 位</summary>
            {cast.slice(6).map(name=><Link key={name} to={"/cast/"+encodeURIComponent(name)}>{name}</Link>)}
          </details>}
        </dd></div>}
      </dl>
      {tags.length>0 && <div className="meta sheet-tags">{tags.map(tag=>
        <Link key={tag} to={"/?tag="+encodeURIComponent(tag)}>{tag}</Link>)}</div>}
      {(schedule || !!row?.platforms?.length) && <div className="sheet-air">
        {!!row?.platforms?.length && <b>放送平台</b>}
        {schedule && <span>{schedule}</span>}
        {row?.platforms?.map(name=><Link key={name} to={"/?platform="+encodeURIComponent(name)}>{name}</Link>)}
      </div>}
    </div>
    <div className="actions">
      {children}
      {!compact && <Follow slug={slug}/>}
      {row && <a href={"https://bgm.tv/subject/"+row.id} target="_blank" rel="noopener noreferrer"
        className="sheet-external">Bangumi <ExternalLink size={15}/></a>}
    </div>
  </section>;
}

export function Related({row}:{row?:Subject}) {
  if (!row?.info?.related.length) return null;
  return <section className="surface"><div className="section-title"><h2>相关作品</h2></div>
    <div className="mine-list">{row.info.related.map(s=>
      <Link key={s.slug} to={seriesPath(s)}><img alt="" loading="lazy" src={s.poster} referrerPolicy="no-referrer"/>
        <div><h3>{s.title}</h3><p>{s.year ? s.year+" 年":"年份待定"}</p></div></Link>)}</div>
  </section>;
}

export function SeriesExtras({official, synopsis, empty}: {
  official:ReturnType<typeof officialVideos>; synopsis?:string; empty?:boolean;
}) {
  return <>
    {official && <section className="on-demand official-links" id="official">
      <div className="section-title"><ExternalLink size={21}/><h2>官方外站 · {official.platform}</h2></div>
      <p>{official.coverage} · 在新标签页打开，观看条件以官方页面为准。</p>
      <div className="mt-3 flex flex-wrap gap-2">
        {official.links.map(link=><a key={link.href} className="secondary" href={link.href}
          target="_blank" rel="noopener noreferrer">{link.label} <ExternalLink size={14}/></a>)}
      </div>
    </section>}
    <section className="intro anime-intro"><h2>番剧简介</h2>
      <p>{synopsis || "暂无简介"}</p>
      {empty && <div>暂无已验证的站内播放线路 <Link to="/?play=1">查看可播番剧</Link></div>}
    </section>
  </>;
}

function EpisodeRange<T>({items, size, label, number, active, children}: {
  items:T[]; size:number; label:string; number:(item:T)=>string; active?:string; children:(items:T[])=>ReactNode;
}) {
  const [chosen, setChosen] = useState<number>();
  if (items.length<=size) return children(items);
  const pages = Math.ceil(items.length/size);
  const focus = active ? Math.max(0,items.findIndex(item=>number(item)===active)) : 0;
  const page = Math.min(chosen ?? Math.floor(focus/size),pages-1);
  return <>
    <div className="ep-range">
      <button type="button" aria-label={label+"上一组"} disabled={!page} onClick={()=>setChosen(page-1)}><ChevronLeft size={16}/></button>
      <select aria-label={label+"分集范围"} value={page} onChange={e=>setChosen(Number(e.target.value))}>
        {Array.from({length:pages},(_,i)=>{
          const from = number(items[i*size]);
          const to = number(items[Math.min(items.length,(i+1)*size)-1]);
          return <option key={i} value={i}>{label} · 第 {from}{to!==from && "–"+to} 集</option>;
        })}
      </select>
      <button type="button" aria-label={label+"下一组"} disabled={page===pages-1} onClick={()=>setChosen(page+1)}><ChevronRight size={16}/></button>
    </div>
    {children(items.slice(page*size,(page+1)*size))}
  </>;
}

function ChapterGuide({slug, position, live, pending, reverse, current, resume, manual}: {
  slug:string; position?:number; live:string[]; pending:string[]; reverse:boolean; current?:string; resume?:string; manual:string[];
}) {
  const guide = useRef<HTMLDetailsElement>(null);
  const [open,setOpen] = useState(false);
  const [chapters,setChapters] = useState<Chapter[]>();
  const [missing,setMissing] = useState(false);
  const [failed,setFailed] = useState(false);
  // 首屏的原生 details 在 React 接管前就能展开，此时 toggle 事件可能已经结束。
  useEffect(()=>{ setOpen(guide.current?.open ?? false); },[]);
  useEffect(()=>{
    if (!open || chapters || failed) return;
    const controller=new AbortController();
    async function load() {
      try {
        const response=await fetch("/api/v1/series/"+encodeURIComponent(slug)+"/chapters", {
          signal:AbortSignal.any([controller.signal,AbortSignal.timeout(6000)]),cache:"no-store",
        });
        if (!response.ok && response.status!==404) throw Error();
        const rows=response.status===404 ? [] : readChapters(await response.json());
        if (!controller.signal.aborted) setChapters(rows);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      }
    }
    void load();
    return ()=>controller.abort();
  },[open,slug,chapters,failed]);
  const all = open && chapters ? chapterList(chapters,live,pending,reverse,manual) : [];
  const gaps = all.filter(row=>row.mode==="missing" || row.mode==="manual");
  const onlyGaps = missing && gaps.length>0;
  const focus = current || (!reverse ? resume : undefined);
  return <details ref={guide} className="chapter-guide" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>Bangumi 正篇目录</summary>
    {failed ? <div role="alert">目录暂时不可用，仍可正常选集。
      <button type="button" onClick={()=>setFailed(false)}>重试</button></div>
    : !chapters ? <p role="status">正在读取正篇目录…</p>
    : !chapters.length ? <p>暂时没有已确认编号的正篇。</p>
    : open && <>
      <div className="chapter-options">
        <span>已核对编号 {all.length} 集</span>
        {gaps.length>0 && <button type="button" aria-pressed={onlyGaps} onClick={()=>setMissing(!onlyGaps)}>
          {onlyGaps ? "查看全部" : (manual.length ? "只看待补和手选" : "只看暂无入口")+"（"+gaps.length+"）"}
        </button>}
      </div>
      <EpisodeRange key={[focus,reverse,onlyGaps].join("/")} items={onlyGaps ? gaps : all}
        size={12} label="正篇" active={focus} number={row=>row.chapter.episode_key}>
        {rows=>rows.map(({chapter:c,mode})=>{
          const other = alternateNumber(slug,c);
          const note = other && "d 动画商店标为第 "+other+" 话";
          return <div className="chapter-entry" key={c.chapter_id}>
            <a target="_blank" rel="noopener noreferrer" href={"https://bgm.tv/ep/"+c.chapter_id}
              aria-label={"查看第 "+c.episode_key+" 集的 Bangumi 章节 "+c.title+(note ? "，"+note : "")}>
              <span>第 {c.episode_key} 集{String(c.number)!==c.episode_key && " · 总第 "+c.number+" 话"}
                {c.air_date && " · "+c.air_date} <ExternalLink size={12}/></span>
              {c.title || "暂无标题"}
              {note && <span>{note}</span>}
            </a>
            {mode==="manual" ? <Link to={playPath({slug,position},c.episode_key)} aria-current={current===c.episode_key ? "page" : undefined}
              aria-label={"第 "+c.episode_key+" 集仅手选"}>仅手选</Link>
              : mode==="live" ? <Link to={playPath({slug,position},c.episode_key)} aria-current={current===c.episode_key ? "page" : undefined}
              aria-label={"播放第 "+c.episode_key+" 集"}>{current===c.episode_key ? "当前集" : "播放"}</Link>
              : mode==="pending" ? <ResolveButton episode={c.episode_key} compact/> : <small>暂无入口</small>}
          </div>;
        })}
      </EpisodeRange>
    </>}
  </details>;
}

export function EpisodePicker({slug, position, episodes, pending, current, resume}: {
  slug:string; position?:number; episodes:Episode[]; pending:string[]; current?:string; resume?:string;
}) {
  const [reverse,setReverse] = useState(false);
  if (!episodes.length && !pending.length) return null;
  const ordered = reverse ? [...episodes].reverse() : episodes;
  const waiting = reverse ? [...pending].reverse() : pending;
  const compact = episodes.length>6;
  const manual = episodes.filter(ep=>ep.manualOnly).map(ep=>ep.episode_key);
  const group = [slug,current,reverse].join("/");
  return <section className="episode-picker" id="episodes">
    <div className="section-title">
      <ListVideo size={21}/><h2>{current ? "选集" : "剧集列表"}</h2>
      {episodes.length+pending.length>1 && <button type="button" className="sort ml-auto"
        aria-pressed={reverse} onClick={()=>setReverse(!reverse)}><ArrowDownUp size={16}/>{reverse ? "倒序" : "正序"}</button>}
    </div>
    <div className="episode-totals">{episodes.length-manual.length} 集可播{manual.length>0 && " · "+manual.length+" 集需手选"}{pending.length>0 && " · "+pending.length+" 集待验播"}</div>
    {/^bgm-[1-9]\d*$/.test(slug) && <ChapterGuide position={position} key={slug} slug={slug} live={episodes.map(ep=>ep.episode_key)}
      pending={pending} manual={manual} reverse={reverse} current={current} resume={resume}/>}
    {episodes.length>0 && <EpisodeRange key={"live"+group} items={ordered} size={current ? 24 : 48} label={manual.length ? "选集" : "可播"}
      active={current || (!reverse ? resume : undefined)} number={ep=>ep.episode_key}>
      {items=><div className={"episodes"+(compact ? " ep-grid" : "")}>
        {items.map(ep=><EpisodeLink position={position} key={ep.episode_key} compact={compact} slug={slug} ep={ep} active={current===ep.episode_key}/>)}
      </div>}
    </EpisodeRange>}
    {pending.length>0 && <div className={"waiting-episodes"+(pending.length>24 ? " grouped" : "")}>
      <EpisodeRange key={"pending"+group} items={waiting} size={24} label="待验" number={key=>key}>
        {items=><OnDemand slug={slug} keys={items}/>}
      </EpisodeRange>
    </div>}
  </section>;
}

export function Showcase({ data, home = false, children }: {data: Detail; home?: boolean; children?:ReactNode}) {
  const { series, episodes } = data;
  const [reverse, setReverse] = useState(false);
  const last = useLibrary().history[series.slug];
  const {key,resume} = resumeEpisode(episodes.map(ep=>ep.episode_key),last);
  const target = episodes.find(ep=>ep.episode_key===key);
  const ordered = reverse ? [...episodes].reverse() : episodes;
  return <>
    <section className="hero">
      <img className="hero-art" alt="" fetchPriority="high" src={series.artwork} />
      <div className="wrap hero-body">
        <div className="eyebrow"><span />{home ? "本期精选" : "番剧详情"}</div>
        <h1>{home ? <Link to={seriesPath(series)}>{series.title}</Link> : series.title}</h1>
        <div className="meta">
          <span>{series.year}</span><span>{updateLabel(series)}</span>
          {series.tags.map(tag => <Link key={tag} to={"/?q=" + encodeURIComponent(tag)}>{tag}</Link>)}
        </div>
        <p>{series.synopsis}{series.next_air_at && <><br/>{airing(series)}</>}</p>
        <div className="flex items-center gap-3">
          {target && <Link to={playPath(series, target.episode_key)} className="primary">
            <Play fill="currentColor" size={18}/>{resume ? "继续观看 · " + target.label : "立即播放"}
          </Link>}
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
      {home && <Link className="more" to={seriesPath(series)}>查看番剧详情 <ChevronRight size={16}/></Link>}
    </section>
  </>;
}
