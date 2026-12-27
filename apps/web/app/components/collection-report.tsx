import { useEffect, useState } from "react";
import { ChevronDown, Database, RefreshCw, Search } from "lucide-react";

type Coverage = {
  episodes:number; shows:number; indexed:number; multi_candidate:number;
  playable:number; playable_shows:number; dual:number; dual_hls?:number; dual_embed_required?:number;
  untested:number;
  failed:number; stale:number; working:number; requested:number;
};

type Provider = {
  provider:string; next_page:number; head_page:number; next_head_at:string;
  head_window:{last_success_at:string|null; started_at:string|null; hours:number|null; next_page:number}|null;
  backfill_finished_at:string|null; paused_until:string|null; last_error:string|null;
  checked_at:string|null; indexed_at:string|null; last_pass_at:string|null;
  records:number; pending:number; unmatched:number; conflicts:number; retrying:number;
  bindings:number; enabled:number; candidates:number; untested:number;
  failed:number; passed:number; playable:number; dual:number;
};

type Entry = { provider:string; title:string; slug:string; label:string };
type Report = {
  as_of:string; coverage:Coverage; providers:Provider[];
  recent:(Entry & {resolved_at:string; dual:boolean; live:boolean; height:number|null; frames:number|null})[];
  failures:(Entry & {last_error:string|null; attempts:number; retry_at:string})[];
};

const number = new Intl.NumberFormat("zh-CN");
const time = new Intl.DateTimeFormat("zh-CN",{
  timeZone:"Asia/Shanghai",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23"
});
const stamp = (s:string|null) => s ? time.format(new Date(s)) : "暂无";
const fmt = (n:number) => number.format(n);
const pct = (n:number,total:number) => total ? (100*n/total).toFixed(1)+"%" : "—";

function CoverageSummary({data:c}: {data:Coverage}) {
  const states = [
    ["双线",c.dual,"dual"],["已可播，待补双线",c.playable-c.dual,"live"],
    ["待首验",c.untested,"idle"],["验播失败",c.failed,"probe-failed"],["待复验",c.stale,"stale"]
  ] as const;
  return <>
    <div className="report-numbers">
      <div><span>收录分集</span><b>{fmt(c.episodes)}</b><small>{fmt(c.shows)} 部日漫</small></div>
      <div><span>已验可播</span><b>{fmt(c.playable)}</b><small>{fmt(c.playable_shows)} 部 · 占收录 {pct(c.playable,c.episodes)}</small></div>
      <div><span>独立双线</span><b>{fmt(c.dual)}</b><small>占可播分集 {pct(c.dual,c.playable)}</small></div>
      <div><span>待首验</span><b>{fmt(c.untested)}</b><small>验播失败 {fmt(c.failed)} · 待复验 {fmt(c.stale)}</small></div>
    </div>
    <div className="coverage-meter" aria-hidden="true">{states.map(([label,n,color]) =>
      n>0 && <i className={color} key={label} style={{flexGrow:n}}/>)}</div>
    <div className="coverage-key">{states.map(([label,n,color])=>
      <span key={label}><i className={color}/>{label} <em>{fmt(n)}</em></span>)}</div>
    {c.dual_hls != null && c.dual_embed_required != null && <p>
      独立双线中，{fmt(c.dual_hls)} 集有两条 HLS，{fmt(c.dual_embed_required)} 集需手动点播站外备线。
    </p>}
    <p>有候选的分集 {fmt(c.indexed)} · 其中双源候选 {fmt(c.multi_candidate)} · 验播中 {fmt(c.working)} · 收到点播请求 {fmt(c.requested)}</p>
    <details className="report-help">
      <summary>如何计算这些数字</summary>
      <p>收录分集按已上架日漫去重，包括有启用候选或有效线路的分集。可播要求线路已启用、可用且未过期。双线还要求至少两条线路来自不同站点及媒体主机。候选数量不代表可播放。</p>
      <p>有两条独立 HLS 时可自动换线。只有依赖站外播放器才能提供第二条线路的分集，才计入手动点播。站外进度由对应平台管理。其他格式的直连组合只计入双线总数。统计不代表每条线路都已核对过片内标题。</p>
      <p>没有可播线路的分集，若有失败记录则计为验播失败，否则有过成功记录的计为待复验，其余计为待首验。验播中和点播请求可以重叠。暂停采集不影响已发布的有效线路。</p>
    </details>
  </>;
}

function ProviderList({providers,asOf}:{providers:Provider[];asOf:string}) {
  const [query,setQuery] = useState("");
  const [issues,setIssues] = useState(false);
  const [limit,setLimit] = useState(8);
  const paused = (p:Provider)=>p.paused_until && Date.parse(p.paused_until)>Date.parse(asOf);
  const rows = providers.filter(p =>
    (!issues || paused(p) || p.last_error || p.conflicts || p.retrying) &&
    p.provider.toLowerCase().includes(query.trim().toLowerCase()));
  const total = (key:"records"|"bindings"|"candidates")=>fmt(providers.reduce((sum,p)=>sum+p[key],0));
  return <>
    <div className="provider-tools">
      <p>{providers.length} 个目录 · {total("records")} 条目录记录 · {total("bindings")} 条永久绑定 · {total("candidates")} 个候选</p>
      <div className="report-search"><Search size={16}/><input value={query} onChange={e=>{setQuery(e.target.value);setLimit(8)}}
        aria-label="查找目录来源" placeholder="查找来源 ID"/></div>
      <label><input type="checkbox" checked={issues} onChange={e=>{setIssues(e.target.checked);setLimit(8)}}/> 仅采集异常</label>
    </div>
    <div className="provider-grid provider-head" aria-hidden="true">
      <span>目录来源 / 进度</span><span>记录 / 绑定</span><span>候选</span><span>未验</span>
      <span>失败</span><span>通过</span><span>有效 / 双线贡献</span><span/>
    </div>
    {rows.slice(0,limit).map(p=>{
      const pausedNow = paused(p);
      const head = p.head_window;
      const mode = !head ? "按页增量" : head.hours ? "按小时增量 · "+head.hours+" 小时" : "按页回查";
      const status = pausedNow ? "冷却中" : p.last_error ? "采集异常" :
        p.backfill_finished_at ? "回填完成" : p.checked_at ? "回填中" : "等待采集";
      return <details className="provider" key={p.provider}>
        <summary className="provider-grid">
          <span className="provider-name"><b>{p.provider}</b>
            <small className={pausedNow || p.last_error ? "warning" : ""}>{status}
              {p.last_error ? " · "+p.last_error : p.backfill_finished_at ? " · "+mode : " · 下页 "+p.next_page}
            </small></span>
          <span data-col="记录 / 绑定">{fmt(p.records)} / {fmt(p.bindings)}</span>
          <span data-col="候选">{fmt(p.candidates)}</span>
          <span data-col="未验">{fmt(p.untested)}</span>
          <span data-col="失败" className={p.failed ? "warning" : ""}>{fmt(p.failed)}</span>
          <span data-col="通过" className={p.passed ? "good" : ""}>{fmt(p.passed)}</span>
          <span data-col="有效 / 双线贡献">{fmt(p.playable)} / {fmt(p.dual)}</span>
          <ChevronDown size={16}/>
        </summary>
        <div className="provider-info">
          <div><b>采集进度</b>
            <p>已回填 {fmt(p.next_page-1)} 页 · 增量游标第 {head?.next_page ?? p.head_page} 页</p>
            <p>{head ? (head.started_at ? "本轮" : "上轮") : ""}{mode}</p>
            {head?.started_at && <p>本轮开始 {stamp(head.started_at)}</p>}
            {head && <p>最近成功增量 {stamp(head.last_success_at)}</p>}
            <p>上次成功翻页 {stamp(p.checked_at)}</p>
            <p>{pausedNow ? "冷却至 "+stamp(p.paused_until) : "下次增量计划 "+stamp(p.next_head_at)}</p>
          </div>
          <div><b>目录匹配</b>
            <p>待核对 {fmt(p.pending)} · 未匹配 {fmt(p.unmatched)}</p>
            <p>冲突 {fmt(p.conflicts)} · 待重试 {fmt(p.retrying)}</p>
            <p>绑定中已启用 {fmt(p.enabled)} · 最近索引 {stamp(p.indexed_at)}</p>
          </div>
          <div><b>验播结果</b>
            <p>已验候选通过率 {pct(p.passed,p.failed+p.passed)}</p>
            <p>最近通过 {stamp(p.last_pass_at)}</p>
            <p>有效分集 {fmt(p.playable)} · 参与双线 {fmt(p.dual)}</p>
          </div>
        </div>
      </details>;
    })}
    {!rows.length && <p className="report-empty">{providers.length ? "没有匹配的来源" : "尚未登记增量采集目录"}</p>}
    {rows.length>8 && <button type="button" className="admin-action" onClick={()=>setLimit(limit>=rows.length ? 8 : limit+8)}>
      {limit>=rows.length ? "收起来源" : "查看更多来源（剩余 "+(rows.length-limit)+" 个）"}</button>}
    <p>候选按来源和分集计数，显示当前版本最后一次验播结果。有效分集包含仍可用的旧线路。一集可由多个来源共同提供，来源贡献不可相加。</p>
  </>;
}

type Props = {token:string; revision:number; onInspect:(slug:string)=>void; disabled:boolean};

export function CollectionReport({token,revision,onInspect,disabled}:Props) {
  const [data,setData] = useState<Report|null>(null);
  const [error,setError] = useState(false);
  const [busy,setBusy] = useState(false);
  const [retry,setRetry] = useState(0);
  const tabs = ["按源采集","最近验播通过","失败候选"];
  const [tab,setTab] = useState(0);
  useEffect(()=>{
    const controller = new AbortController();
    async function update() {
      setBusy(true);
      try {
        const res = await fetch("/api/admin/stats",{headers:{authorization:"Bearer "+token},cache:"no-store",
          signal:AbortSignal.any([controller.signal,AbortSignal.timeout(15000)])});
        if (!res.ok) throw Error();
        const report:Report = await res.json();
        if (!controller.signal.aborted) {setData(report); setError(false)}
      } catch {
        if (!controller.signal.aborted) setError(true);
      } finally {
        if (!controller.signal.aborted) setBusy(false);
      }
    }
    void update();
    const handle = window.setInterval(()=>{if (!document.hidden) void update()},45000);
    return ()=>{controller.abort(); window.clearInterval(handle)};
  },[token,revision,retry]);

  const events = data && (tab===1 ? data.recent : data.failures);
  return <section className="collection-report" aria-label="采集与验播统计">
    <div className="report-heading">
      <h2><Database size={19}/>采集与验播</h2>
      <small>全站 · 北京时间 {data ? stamp(data.as_of) : ""}</small>
      <button type="button" aria-label="刷新统计" disabled={busy} onClick={()=>setRetry(n=>n+1)}>
        <RefreshCw size={16} className={busy ? "motion-safe:animate-spin" : ""}/></button>
    </div>
    {error && <p role="alert" className="warning">统计更新失败，{data ? "当前显示上次结果。" : "请稍后重试。"}
      <button className="underline" disabled={busy} onClick={()=>setRetry(n=>n+1)}>重试</button></p>}
    {!data && !error && <p role="status">正在汇总采集与验播记录…</p>}
    {data && <>
      <CoverageSummary data={data.coverage}/>
      <div className="report-tabs" role="group" aria-label="切换统计内容">{tabs.map((label,i)=>
        <button key={label} type="button" aria-pressed={tab===i} onClick={()=>setTab(i)}>{label}</button>)}</div>
      <div hidden={tab!==0}><ProviderList providers={data.providers} asOf={data.as_of}/></div>
      {tab!==0 && events && <>
        <p>{tab===1 ? "按当前候选最近一次成功时间排序，最多 12 条。状态反映当前线路可用性。" :
          "列出未在验播中的失败候选，按可重试时间排序，最多 12 条。其他来源可能已可播放。"}</p>
        {!events.length && <p className="report-empty">暂无符合条件的记录</p>}
        {events.map((e,i)=><div className="report-event" key={e.slug+"/"+e.provider+"/"+e.label+"/"+i}>
          <button className="text-left" disabled={disabled} onClick={()=>onInspect(e.slug)}>{e.title} · {e.label}</button>
          <span>{e.provider}</span>
          {"resolved_at" in e ? <>
            <small className={e.live ? "good" : ""}>{e.live ? (e.dual ? "本集双线" : "线路有效") : "线路已失效"}
              {e.height && e.frames ? <><br/>{e.height}p · 已解码 {fmt(e.frames)} 帧</> : null}</small>
            <small>{stamp(e.resolved_at)} 通过</small>
          </> : <>
            <small className="warning">{e.last_error || "验播失败"} · {e.attempts} 次</small>
            <small>{Date.parse(e.retry_at)<=Date.parse(data.as_of) ? "已到重试时间" : stamp(e.retry_at)+" 可重试"}</small>
          </>}
        </div>)}
      </>}
    </>}
  </section>;
}
