import {seriesPath} from "../lib/urls";
import {DownloadPanel,type DownloadState} from "./download";
import type {Line} from "../lib/library";
import {useEffect,useState} from "react";
import {Link} from "react-router";
import {Bell, Bookmark, Check, ChevronRight, Heart, History, Share2, ThumbsUp, Trash2} from "lucide-react";
import {useAccount,mark,clearPersonal,clock,useLibrary,watchPath,type SavedKind,remember} from "../lib/library";
import type {card} from "../lib/popular.server";
import {historyPath} from "../lib/library-filters";
type Card=ReturnType<typeof card>;

export function EpisodeActions({slug,episode,lines,title,onDownload,embedded,packing}:{
  slug:string;episode:string;lines:Line[];title:string;onDownload:(state:DownloadState)=>void;
  embedded:boolean;packing:boolean;
}) {
  const {ready}=useAccount();
  const path=watchPath(slug,episode);
  const lib=useLibrary();
  const direct=lines.filter(line=>line.quality!=="EMBED" && !line.wrongEpisode);
  const [copied,setCopied]=useState(false);
  const [address,setAddress]=useState("");
  const favorite=lib.favorites.includes(path), liked=lib.likes.includes(path);
  async function share() {
    try {await navigator.clipboard.writeText(location.href);setCopied(true);}
    catch {setAddress(location.href);}
  }
  return <div className="episode-actions">
    <button disabled={!ready} aria-pressed={favorite} onClick={()=>mark("favorites",path)}>
      <Bookmark size={16} fill={favorite?"currentColor":"none"}/>{favorite?"已收藏":"收藏本集"}
    </button>
    <button disabled={!ready} aria-pressed={liked} onClick={()=>mark("likes",path)}>
      <ThumbsUp size={16}/>{liked?"已赞":"点赞"}
    </button>
    <button onClick={share}>{copied?<Check size={16}/>:<Share2 size={16}/>}{copied?"链接已复制":"分享"}</button>
    {direct.length>0 && (!embedded || packing) &&
      <DownloadPanel episode={path} lines={direct} title={title} onDownload={onDownload}/>}
    {embedded && <button disabled={!ready || lib.episodes[path]?.ended}
          onClick={()=>remember(slug,episode,0,true)}>
          <Check size={16}/>{lib.episodes[path]?.ended?"已看完":"标记看完"}
        </button>}
    {address && <input aria-label="分享地址" readOnly onFocus={e=>e.target.select()} value={address}/>}
  </div>;
}

export function CollectionNav({tab}:{tab:string|null}) {
  return <div className="board-tabs personal-tabs">
    {([["following","我的追番"],["favorites","分集收藏"],["likes","赞过的集数"],["history","观看历史"]] as const).map(([key,label])=>
      <Link key={key} to={"/"+key} aria-current={key===tab?"page":undefined}>{label}</Link>)}
    <Link to="/cast">关注的声优</Link>
  </div>;
}

export function ClearRecords({kind}:{kind:SavedKind|"history"}) {
  const {user}=useAccount();
  const text=kind==="history"?"观看历史和续播进度":kind==="favorites"?"分集收藏":"点赞记录";
  return <button className="sort" onClick={()=>{
    if (window.confirm("确认清空"+(user?"账号中所有设备的":"此浏览器中的全部")+text+"？其他记录将保留。")) clearPersonal(kind);
  }}><Trash2 size={15}/>清空</button>;
}

export function SavedEpisodes({items,kind}:{items:Card[];kind:"favorites"|"likes"}) {
  const lib=useLibrary();
  const {user}=useAccount();
  const index=new Map(items.map(item=>[item.slug,item]));
  const [limit,setLimit]=useState(24);
  const entries=lib[kind].flatMap(path=>{
    const [,base,slug,key]=path.split("/");
    const item=index.get(slug);
    return base==="anime" && item && key ? [{item,key,path}]:[];
  });
  return <>
    <div className="library-results"><span>共 {entries.length} 集 · {user?"账号同步":"仅此浏览器"}</span>
      {!!lib[kind].length && <ClearRecords kind={kind}/>}</div>
    <div className="saved-episodes">{entries.slice(0,limit).map(({item,key,path})=>{
      const progress=lib.episodes[path];
      return <article key={path}><Link to={historyPath(item,key)}><img src={item.poster} loading="lazy" alt=""/>
        <div><h3>{item.title}</h3><p>第 {key} 集{progress && (progress.ended?" · 已看完":" · 看到 "+clock(progress.time))}</p></div>
      </Link><button className="tool" onClick={()=>mark(kind,path)} aria-label={kind==="favorites"?"取消收藏":"取消点赞"}>
        {kind==="favorites"?<Heart size={17} fill="currentColor"/>:<ThumbsUp size={17}/>}</button></article>;
    })}</div>
    {!entries.length && <div className="empty">这里还没有分集<Link to="/library" className="secondary">发现番剧</Link></div>}
    {entries.length>limit && <button className="secondary" onClick={()=>setLimit(limit+24)}>加载更多</button>}
  </>;
}

export function PersonalRows() {
  const {follows,history}=useLibrary();
  const [rows,setRows]=useState<Card[]>([]);
  const recent=Object.keys(history).sort((a,b)=>history[b].updated-history[a].updated);
  const ids=[...new Set([...follows.slice(-32),...recent.slice(0,16)])].join(",");
  useEffect(()=>{
    if (!ids) {setRows([]);return;}
    const controller=new AbortController();
    fetch("/suggest?ids="+encodeURIComponent(ids),{signal:controller.signal})
      .then(r=>r.ok?r.json():[]).then(v=>{if (!controller.signal.aborted && Array.isArray(v)) setRows(v);})
      .catch(()=>{});
    return ()=>controller.abort();
  },[ids]);
  const updates=rows.filter(s=>follows.includes(s.slug) && s.episodes && s.latest>Number(history[s.slug]?.key||0));
  const cont=rows.filter(s=>history[s.slug] && !updates.includes(s) && s.episodes &&
    (!history[s.slug].ended || s.latest>Number(history[s.slug].key)))
    .sort((a,b)=>history[b.slug].updated-history[a.slug].updated);
  return <>{([[updates,"追番更新","following",Bell],[cont,"继续观看","history",History]] as const).map(([items,label,tab,Icon])=>
    items.length>0 && <section key={tab} className="mine"><div className="section-title">
      <Icon size={20}/><h2>{label}</h2><Link className="sort ml-auto" to={"/"+tab}>查看全部<ChevronRight size={15}/></Link>
    </div><div className="mine-list">{items.slice(0,6).map(s=>{
      const last=history[s.slug];
      const to=last?historyPath(s,String(Number(last.key)+(last.ended?1:0))):seriesPath(s);
      return <Link key={s.slug} to={to}><img src={s.poster} alt="" loading="lazy"/>
        <div><h3>{s.title}</h3><p>{tab==="following"?"更新至第 "+s.latest+" 集":"第 "+last.key+" 集"}</p>
          {last && <small>上次{last.ended?"看完第 "+last.key+" 集":"看到 "+clock(last.time)}</small>}
        </div></Link>;
    })}</div></section>)}</>;
}
