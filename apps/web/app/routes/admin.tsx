import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { Activity, ArrowRight, RefreshCw, ShieldCheck } from "lucide-react";

export const meta = () => [{title:"采集管理 · iAnime"}, {name:"robots",content:"noindex,nofollow"}];

type Source = {
  id:string; name:string; kind:string; enabled:boolean; interval_minutes:number;
  slug:string; rule_name:string|null; rule_version:string|null; search_mode:string|null; chapter_mode:string|null;
  rule_indexed:boolean|null; playback_probe:{episode:number;mode:string;height:number}[]|null;
  last_poll_at:string|null; next_run_at:string; last_error:string|null;
};
type Job = {source_id:string; episode_key:string; title:string; state:string; attempts:number; last_error:string|null};
type Line = {id:number; name:string; quality:string; enabled:boolean; available:boolean};
type Entry = {id:number; title:string; label:string; key:string; published:boolean; lines:Line[]};
type Show = {id:number; slug:string; title:string; published:boolean; anilist_id:number|null; country_code:string|null; episodes:Entry[]};
type Season = {anilist_id:number;native_title:string;season_name:string;aired:number;total_episodes:number|null;
  next_air_at:number|null;finished:boolean};
type Data = { sources:Source[]; jobs:Job[]; catalog:Show[]; seasonal:Season[] };
type Command = { type:"source"|"sync"|"line"|"series"|"episode"; id:string|number; enabled?:boolean };
const states: Record<string,string> = {pending:"待处理", running:"检查中", ready:"已入库", failed:"失败"};
const stamp = (at:string|null) => at ? new Date(at).toLocaleString("zh-CN",{hour12:false}) : "尚未连接";

export default function Admin() {
  const [token,setToken] = useState("");
  const [data,setData] = useState<Data|null>(null);
  const [notice,setNotice] = useState("");
  const [busy,setBusy] = useState(false);
  const [filter,setFilter] = useState("");
  const generation = useRef(0);
  const refresh = useCallback(async (key:string, change?:Command) => {
    if (!key) return;
    const id = ++generation.current;
    const headers = {authorization:"Bearer "+key, "content-type":"application/json"};
    try {
      if (change) {
        setBusy(true);
        const response = await fetch("/api/admin/control", {method:"POST", headers,
          body:JSON.stringify(change),signal:AbortSignal.timeout(8000)});
        if (!response.ok) throw Error("操作失败，请刷新后重试");
      }
      const r = await fetch("/api/admin/overview", {headers,cache:"no-store",signal:AbortSignal.timeout(8000)});
      if (!r.ok) throw Error(r.status === 404 ? "管理接口未启用" : "请检查管理令牌");
      const overview = await r.json();
      if (id !== generation.current) return;
      setData(overview);
      setToken(key);
      setNotice(change?.type === "sync" ? "已安排同步，等待采集器领取" : "");
    } catch (e) {
      if (id === generation.current) setNotice(e instanceof Error ? e.message : "暂时无法连接后台");
    } finally { if (id === generation.current) setBusy(false); }
  }, []);
  useEffect(() => {
    if (!token || busy) return;
    const timer = setInterval(() => {if (!document.hidden) void refresh(token);}, 10000);
    return () => clearInterval(timer);
  }, [token,refresh,busy]);
  function control(change:Command, label:string) {
    return <button className="admin-action" disabled={busy} onClick={()=>void refresh(token,change)}>{label}</button>;
  }
  if (!data) return <section className="wrap admin empty">
    <ShieldCheck size={38}/><h1>采集管理</h1>
    <form className="flex gap-3 flex-wrap justify-center" onSubmit={e=>{
      e.preventDefault();
      void refresh(String(new FormData(e.currentTarget).get("token")).trim());
    }}>
      <input aria-label="管理令牌" name="token" required type="password" autoComplete="off" placeholder="管理令牌"/>
      <button className="primary">进入后台 <ArrowRight size={17}/></button>
    </form>
    <p role="status">{notice || "令牌仅在当前页面有效"}</p>
  </section>;
  const sources = data.sources.filter(s=>!filter || s.slug===filter);
  const selected = sources.filter(s=>s.rule_indexed == null || s.playback_probe);
  const pending = sources.filter(s=>s.rule_indexed != null && !s.playback_probe);
  const jobs = data.jobs.filter(j=>!filter||sources.some(s=>s.id===j.source_id));
  const catalog = data.catalog.filter(s=>!filter||s.slug===filter);
  const sourceRow = (s:Source) => <div key={s.id} className="row">
    <div className="grow"><b>{s.name}</b> · {s.kind === "kazumi" ? "Kazumi" : s.kind}
      {s.rule_indexed != null && (s.rule_indexed ? " · 索引内" : " · 未列入索引")}
      {s.rule_name && <p>{s.rule_name} {s.rule_version ? "v"+s.rule_version : ""}
        {s.search_mode && " · 检索 "+s.search_mode.toUpperCase()+" → 分集 "+s.chapter_mode?.toUpperCase()}</p>}
      {s.playback_probe && <p>上次通过 · {s.playback_probe.some(p=>p.mode==="webview")?"WebView":"直连"}
        {" · "+s.playback_probe.length+" 集 · "+Math.min(...s.playback_probe.map(p=>p.height))+"p"}</p>}
      <p>{s.id} · 每 {s.interval_minutes} 分钟检查</p>
      <p>最近连接 {stamp(s.last_poll_at)} {s.enabled ? " · 下次同步 " + stamp(s.next_run_at) : " · 已暂停"}</p>
      {s.last_error && <strong>{s.last_error}</strong>}</div>
    {s.enabled && control({type:"sync",id:s.id},s.last_error?"重试":"立即同步")}
    {control({type:"source",id:s.id,enabled:!s.enabled},s.enabled?"暂停采集":"启用采集")}
  </div>;
  return <section className="wrap admin">
    <div className="between">
      <h1>采集管理</h1>
      <div className="flex gap-4"><button aria-label="刷新" disabled={busy} onClick={()=>void refresh(token)}><RefreshCw size={18}/></button>
        <button onClick={()=>{generation.current++;setBusy(false);setToken("");setData(null);setNotice("");}}>退出</button></div>
    </div>
    <p role="status">{notice}</p>
    {data.seasonal.length>0 && <>
      <h2>季度追更 <small>{data.seasonal.length} 部跟踪中</small></h2>
      <select aria-label="筛选番剧" className="max-w-full bg-slate-800 p-3 rounded-lg" value={filter}
        onChange={e=>setFilter(e.target.value)}>
        <option value="">全部番剧</option>
        {data.catalog.map(s=><option key={s.slug} value={s.slug}>{s.title}</option>)}
      </select>
      <details className="my-4"><summary className="cursor-pointer">放送进度与待补集数</summary>
        {data.seasonal.map(w=>{
          const show=data.catalog.find(s=>s.anilist_id===w.anilist_id);
          if (filter && (show?.slug ?? "anilist-"+w.anilist_id)!==filter) return null;
          const ready=show?.episodes.filter(ep=>ep.lines.some(l=>l.available)).length??0;
          return <div className="row" key={w.anilist_id}><span className="grow">{show?.title??w.native_title}</span>
            <small>{w.season_name} · 已播 {w.aired} · 已采 {ready} · 待补 {Math.max(0,w.aired-ready)}</small>
            <small>{w.next_air_at?stamp(new Date(w.next_air_at*1000).toISOString()):w.finished?"已完结":"等待排期"}</small></div>
        })}
      </details>
    </>}
    <h2><Activity size={20}/> 在线来源 <small>{selected.length} / {sources.length} 已接入</small></h2>
    <p>仅收录 AniList 标记为日本出品的动画。<a className="admin-link" href="https://github.com/Predidit/KazumiRules">Kazumi 规则库 ↗</a></p>
    {!data.sources.length && <p>尚无来源，启动采集器登记配置。</p>}
    {selected.map(sourceRow)}
    {pending.length>0 && <details className="my-5">
      <summary className="cursor-pointer">未接入的规则 · {pending.length}</summary>
      {pending.map(sourceRow)}
    </details>}
    <h2>最近任务 <small>{jobs.length}</small></h2>
    {jobs.map(j=><div className="row" key={j.source_id+"/"+j.episode_key}>
      <span className="grow">{j.source_id} · 第 {j.episode_key} 集 · {j.title}</span>
      <small>已检查 {j.attempts} 次</small><b>{states[j.state]}</b>
      {j.last_error && <strong>{j.last_error}</strong>}
    </div>)}
    <h2>番剧与线路 <small>{catalog.length} 部</small></h2>
    {catalog.map(s=>s.country_code !== "JP" || !s.anilist_id ? <article key={s.id}>
      <div className="row"><span className="grow">{s.title}</span><small>未通过日漫校验，前台不可见</small></div>
    </article> : <article key={s.id}>
      <div className="row"><Link className="grow" to={"/anime/"+s.slug}>{s.title} ↗</Link>
        <a className="admin-link" href={"https://anilist.co/anime/"+s.anilist_id}>日本 · AniList {s.anilist_id} ↗</a>
        {control({type:"series",id:s.id,enabled:!s.published},s.published?"整部下架":"整部上架")}</div>
      {s.episodes.map(ep=><div className="entry" key={ep.id}>
        <div className="row"><span className="grow">{ep.label} · {ep.title}</span>
          {control({type:"episode",id:ep.id,enabled:!ep.published},ep.published?"下架本集":"上架本集")}</div>
        {ep.lines.map(l=><div className="row" key={l.id}>
          <small className="grow">{l.name} · {l.quality} · {!l.available?"来源已撤回":l.enabled?"已启用":"已停用"}</small>
          {control({type:"line",id:l.id,enabled:!l.enabled},l.enabled?"停用线路":"启用线路")}
        </div>)}
      </div>)}
    </article>)}
  </section>;
}
