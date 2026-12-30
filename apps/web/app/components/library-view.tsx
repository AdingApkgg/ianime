import {ClearRecords,CollectionNav,SavedEpisodes} from "../components/personal";
import {Crumbs} from "../components/discovery";
import { useState } from "react";
import { CalendarDays, ChevronDown, RotateCcw, Search, SlidersHorizontal, X } from "lucide-react";
import { Form, Link, useNavigate, useSearchParams } from "react-router";
import type {libraryData} from "../lib/browse.server";
import {usePersonalCards} from "../lib/personal-cards";
import {seriesPath} from "../lib/urls";
import { BoardTabs, Posters } from "../components/posters";
import { clock, useLibrary } from "../lib/library";
import {
  facets, historyPath, libraryUrl, paginate, sortLabels, statusLabels, type Facet,
} from "../lib/library-filters";
const labels = {tag:"标签",year:"年份",status:"播出",format:"类型",platform:"平台"};

function FacetRow({name,values,params}: {name:Facet; values:string[]; params:URLSearchParams}) {
  const [expanded,setExpanded] = useState(false);
  const selected = params.getAll(name).filter(Boolean);
  const options = [...new Set([...values,...selected])];
  if (!options.length) return null;
  const visible = options.filter((v,i)=>i<9 || selected.includes(v));
  return <div className="filter-row" role="group" aria-label={labels[name]}>
    <div className="filter-label">{labels[name]}</div>
    <div className={"filter-values"+(expanded ? " expanded" : "")}>
      <Link to={libraryUrl(params,name)} preventScrollReset aria-current={!selected.length || undefined}>全部</Link>
      {(expanded ? options : visible).map(value=>
        <Link key={value} to={libraryUrl(params,name,value)} preventScrollReset
          aria-current={selected.includes(value) || undefined}>
          {name==="status" && Object.hasOwn(statusLabels,value) ? statusLabels[value as keyof typeof statusLabels] : value}
        </Link>)}
    </div>
    {options.length>visible.length && <button type="button" className="filter-more" aria-expanded={expanded}
      onClick={()=>setExpanded(!expanded)} aria-label={(expanded?"收起":"展开")+labels[name]}>
      {expanded?"收起":"更多"}<ChevronDown size={14}/>
    </button>}
  </div>;
}

function seasonLabel(value:string) {
  const [year,quarter] = value.split("-Q");
  return year+" 年 "+["冬","春","夏","秋"][Number(quarter)-1]+"季";
}

export function LibraryView({data}:{data:Awaited<ReturnType<typeof libraryData>>}) {
  const [query] = useSearchParams();
  const params=new URLSearchParams(query);
  const tab=data.tab;
  if (tab) params.set("tab",tab);
  const navigate = useNavigate();
  const lib = useLibrary();
  const {follows,history} = lib;
  const [showFilters,setShowFilters] = useState(false);
  const q = params.get("q")?.trim() ?? "";
  const season = params.get("season") || "";
  const current = season==="current";
  const sort = params.get("sort") || "";
  const selected = facets.reduce((n,key)=>n+params.getAll(key).length,0);
  const reset = tab ? "/"+tab : "/library";
  const hasFilters = !!(selected || q || season || data.play || sort || data.board);
  const heading = tab==="following" ? "我的追番" : tab==="history" ? "观看历史" :
    q ? "搜索 · "+q : current ? "当季新番" : "番剧库";
  const defaultSort = data.board ? "按 Bangumi "+data.board.label+"排序" :
    tab==="history" ? "最近观看" : tab==="following" ? "最近追番" : "按收录顺序";
  const sortKey = Object.hasOwn(sortLabels,sort) ? sort as keyof typeof sortLabels : "";
  const followOrder = new Map(follows.map((slug,i)=>[slug,i]));
  const slugs = tab==="following" ? follows : tab==="history" ? Object.keys(history) :
    tab==="favorites" || tab==="likes" ? lib[tab].map(path=>path.split("/")[2]).filter(Boolean) : [];
  const order = data.order && new Map(data.order.map((slug,index)=>[slug,index]));
  const cards=usePersonalCards(order ? slugs.filter(slug=>order.has(slug)) : slugs);
  const personal=[...cards.rows];
  if (sortKey && order) personal.sort((a,b)=>order.get(a.slug)!-order.get(b.slug)!);
  if (!sortKey) personal.sort((a,b)=>tab==="history" ? history[b.slug].updated-history[a.slug].updated :
    followOrder.get(b.slug)!-followOrder.get(a.slug)!);
  const {items,page,pages,count} = tab ? paginate(personal, Number(params.get("page"))) : data;
  const pageUrl = (n:number) => libraryUrl(params,"page",n===1 ? undefined : String(n));

  if (tab && (cards.loading || cards.failed)) return <section className="wrap library">
    <CollectionNav tab={tab}/><p role="status">{cards.failed ? "片单加载失败，请刷新重试。" : "正在读取片单…"}</p>
  </section>;
  if (tab==="favorites" || tab==="likes") return <section className="wrap library">
    <Crumbs title="我的片单"/><h1>{tab==="favorites"?"分集收藏":"赞过的集数"}</h1>
    <CollectionNav tab={tab}/><SavedEpisodes items={personal} kind={tab}/>
  </section>;
  return <section className="wrap library">
    <Crumbs title={heading}/>
    {tab && <CollectionNav tab={tab}/>}
    <div className="section-title library-heading">
      <h1>{heading}</h1>
      <Form method="get" action={tab ? "/"+tab : "/"} role="search" className="library-search">
        {[...params].filter(([key])=>key!=="page" && key!=="q" && key!=="tab").map(([key,value],i)=>
          <input type="hidden" key={i} name={key} value={value}/>)}
        <Search size={17} aria-hidden/>
        <input key={q} type="search" name="q" defaultValue={q} maxLength={60}
          aria-label="库内搜索" placeholder="搜索番名、标签或简介"/>
        {q && <Link aria-label="清除搜索" to={libraryUrl(params,"q")}><X size={16}/></Link>}
        <button type="submit" aria-label="提交库内搜索">搜索</button>
      </Form>
    </div>

    {!tab && <BoardTabs library boards={data.boards} active={data.board}
      url={board=>libraryUrl(params,"board",board?.key)}/>}
    <div className="library-tools">
      <label className="library-select">
        <CalendarDays size={16} aria-hidden/>
        <select aria-label="放送季度" value={season} onChange={e=>navigate(libraryUrl(params,"season",e.target.value))}>
          <option value="">全部季度</option>
          <option value="current">当季新番</option>
          {data.options.season.map(s=><option value={s} key={s}>{seasonLabel(s)}</option>)}
        </select>
      </label>
      <Link className="secondary library-play" aria-current={data.play || undefined}
        to={libraryUrl(params,"play",data.play ? undefined : "1")} preventScrollReset>
        {data.play?"查看全部":"仅看可播"}
      </Link>
      <button type="button" className="library-expand" aria-controls="library-filters" aria-expanded={showFilters}
        onClick={()=>setShowFilters(!showFilters)}>
        <SlidersHorizontal size={15}/>{showFilters?"收起":"筛选"}{selected ? " "+selected : ""}
      </button>
      {hasFilters && <Link className="library-reset" to={reset}><RotateCcw size={14}/>重置</Link>}
    </div>
    <div id="library-filters" className={"library-filters"+(showFilters?" shown":"")}>
      {facets.map(key=><FacetRow key={key} name={key} values={data.options[key]} params={params}/>)}
      <p className="filter-hint">多选标签需全部符合，其余各项匹配任一选项即可。{data.options.platform.length>0 &&
        "平台为放送记录，实际可看地区以平台为准。"}</p>
    </div>

    {!tab && <div className="library-sorts">
      {(["added","score","eps","title"] as const).map(key=>
        <Link key={key} to={libraryUrl(params,"sort",key)} aria-current={sortKey===key?"page":undefined}>{sortLabels[key]}</Link>)}
    </div>}
    <div className="library-results">
      {tab==="history" && !!Object.keys(history).length && <ClearRecords kind="history"/>}
      <p className="result-count" role="status">{current && seasonLabel(data.season)+" · "}共 {count} 部
        {data.play && " · 仅可播"}</p>
      <label className="library-select">
        <select value={sortKey} aria-label="排序" onChange={e=>navigate(libraryUrl(params,"sort",e.target.value),{preventScrollReset:true})}>
          <option value="">{defaultSort}</option>
          {Object.entries(sortLabels).map(([key,label])=><option key={key} value={key}>{label}</option>)}
        </select>
      </label>
    </div>
    {tab==="history" ? <div className="gallery watch-history">{items.map(s=>{
      const last = history[s.slug];
      const to = historyPath(s,last.key);
      return <Link key={s.slug} to={to}>
        <img src={s.poster} alt="" loading="lazy" referrerPolicy="no-referrer"/>
        <div><h3>{s.title}</h3>
          <p>第 {last.key} 集 · {last.ended ? "已看完本集" : "看到 "+clock(last.time)}</p>
          <small>{to===seriesPath(s) ? (s.episodes ? "查看可播集数" : "暂无可播线路 · 查看详情") : "继续观看"}</small>
        </div>
      </Link>;
    })}</div> : <Posters items={items} board={data.board}/>}
    {!items.length && !data.offline && <div className="empty">{hasFilters?"没有找到相关番剧":"这里暂时为空"}
      <Link className="secondary" to={hasFilters ? reset : "/"}>{hasFilters?"清空筛选":"回首页看看"}</Link></div>}
    {pages>1 && <div className="pages" role="navigation" aria-label="番剧分页">
      {page>1 && <Link to={pageUrl(page-1)}>上一页</Link>}
      {Array.from({length:pages},(_,i)=>i+1).filter(i=>i===1 || i===pages || Math.abs(i-page)<=1)
        .map(i=><Link key={i} to={pageUrl(i)} aria-current={page===i?"page":undefined}>{i}</Link>)}
      {page<pages && <Link to={pageUrl(page+1)}>下一页</Link>}
    </div>}
  </section>;
}
