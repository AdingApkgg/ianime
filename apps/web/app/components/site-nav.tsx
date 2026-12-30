import {seriesPath,hasCatalogFilters} from "../lib/urls";
import {useAccount} from "../lib/library";
import {UserRound} from "lucide-react";
import {Dialog} from "@base-ui/react/dialog";
import {ArrowUp, Bookmark, CalendarDays, CodeXml, Heart, History, House, Library, Menu, Mic, Search, Shapes, Trophy, X} from "lucide-react";
import {useEffect, useState} from "react";
import {Link, useLocation, useNavigate} from "react-router";
import type {suggestions} from "../lib/popular.server";

const links = [
  ["/","首页",House],["/library","番剧库",Library],["/genres","分类",Shapes],
  ["/rankings","排行榜",Trophy],["/schedule","放送表",CalendarDays],["/cast","声优",Mic],
  ["/following","我的追番",Bookmark],["/favorites","分集收藏",Heart],
  ["/history","观看历史",History],
] as const;

function SearchBox() {
  const [open,setOpen]=useState(false);
  const {pathname,search}=useLocation();
  const params=new URLSearchParams(search);
  const scoped=(pathname==="/library" || pathname==="/" && hasCatalogFilters(params)) && !params.has("tab");
  const [query,setQuery]=useState("");
  const [hits,setHits]=useState<ReturnType<typeof suggestions>>([]);
  const [selected,setSelected]=useState(-1);
  const navigate=useNavigate();
  useEffect(()=>{
    setHits([]);setSelected(-1);
    if (!open || !query.trim()) return;
    const controller=new AbortController();
    const timer=setTimeout(async()=>{
      try {
        const r=await fetch("/suggest?q="+encodeURIComponent(query.trim()),{signal:controller.signal});
        if (r.ok) {
          const items=await r.json();
          if (!controller.signal.aborted && Array.isArray(items)) setHits(items);
        }
      } catch { /* 联想失败时仍可提交库内搜索。 */ }
    },180);
    return ()=>{clearTimeout(timer);controller.abort();};
  },[open,query]);
  return <Dialog.Root open={open} onOpenChange={v=>{setOpen(v);if(v)setQuery(scoped?params.get("q")??"":"");}}>
    <Dialog.Trigger aria-label="搜索" className="tool open-search"><Search size={18}/><span>搜索番剧</span></Dialog.Trigger>
    <Dialog.Portal><Dialog.Backdrop className="backdrop"/>
      <Dialog.Popup className="search-dialog">
        <div className="flex items-center justify-between">
          <Dialog.Title className="text-xl font-bold">搜索番剧</Dialog.Title>
          <Dialog.Close aria-label="关闭" className="tool"><X size={20}/></Dialog.Close>
        </div>
        <form className="flex gap-2 mt-5" onSubmit={e=>{
          e.preventDefault();setOpen(false);
          if (hits[selected]) return navigate(seriesPath(hits[selected]));
          const filters=scoped?new URLSearchParams(params):new URLSearchParams();
          filters.delete("page");
          if (query.trim()) filters.set("q",query.trim());else filters.delete("q");
          navigate("/?"+filters);
        }}>
          <input autoFocus type="search" value={query} autoComplete="off" maxLength={60}
            aria-label="番名或标签" placeholder="番名、日文名、标签或简介" onChange={e=>setQuery(e.target.value)}
            onKeyDown={e=>{
              if (e.nativeEvent.isComposing || !hits.length || !["ArrowDown","ArrowUp"].includes(e.key)) return;
              e.preventDefault();
              setSelected(e.key==="ArrowDown"?(selected+1)%hits.length:selected<=0?hits.length-1:selected-1);
            }}/>
          <button className="primary">搜索</button>
        </form>
        <div className="suggestions" aria-live="polite">
          {hits.map((s,i)=><Link key={s.slug} to={seriesPath(s)} data-selected={i===selected} onClick={()=>setOpen(false)}>
            <img alt="" src={s.poster} referrerPolicy="no-referrer"/><span>{s.title}</span><small>{s.year ?? "年份待定"}</small>
          </Link>)}
        </div>
      </Dialog.Popup>
    </Dialog.Portal>
  </Dialog.Root>;
}

export function Header() {
  const {pathname,search}=useLocation();
  const {user,unread}=useAccount();
  const active=pathname.startsWith("/cast/")?"/cast":
    pathname==="/" && hasCatalogFilters(new URLSearchParams(search)) ? "/library" : pathname;
  const [open,setOpen]=useState(false);
  const nav=links.map(([url,title,Icon])=><Link key={url} to={url} aria-current={active===url?"page":undefined} onClick={()=>setOpen(false)}>
    <Icon size={17}/>{title}</Link>);
  return <header className="top"><div className="wrap flex items-center">
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger className="tool mobile-menu" aria-label="打开菜单"><Menu size={21}/></Dialog.Trigger>
      <Dialog.Portal><Dialog.Backdrop className="backdrop"/><Dialog.Popup className="site-drawer">
        <div className="flex justify-between items-center"><Dialog.Title>iAnime</Dialog.Title>
          <Dialog.Close className="tool" aria-label="关闭菜单"><X size={18}/></Dialog.Close></div>
        {nav}
      </Dialog.Popup></Dialog.Portal>
    </Dialog.Root>
    <Link className="brand" to="/"><img alt="" width="36" height="36" src="/mark.svg"/>iAnime</Link>
    <nav aria-label="主导航">{nav}</nav>
    <div className="ml-auto flex items-center gap-2">
      <SearchBox/>
      <Link className="tool account-link" to="/account" aria-label={user?"我的账号":"登录或注册"} title={user?.name??"登录或注册"}>
        {user?<b>{user.name[0].toUpperCase()}</b>:<UserRound size={19}/>}
        {!!unread&&<i aria-label="有新消息"/>}
      </Link>
      <a href="https://github.com/AdingApkgg/ianime" className="tool" aria-label="GitHub 源码"><CodeXml size={20}/></a>
    </div>
  </div></header>;
}

export function Footer() {
  const [visible,setVisible]=useState(false);
  useEffect(()=>{
    const update=()=>setVisible(window.scrollY>680);
    update();window.addEventListener("scroll",update,{passive:true});
    return ()=>window.removeEventListener("scroll",update);
  },[]);
  return <footer className="wrap site-footer"><div>
    {links.slice(1,6).map(([url,title])=><Link key={url} to={url}>{title}</Link>)}
  </div><div>目录来自 <a href="https://bgm.tv/">Bangumi</a> · <a href="https://github.com/bangumi-data/bangumi-data">bangumi-data</a> · <a href="https://github.com/rensetsu/db.bangumi.rensetsu-xingxi">Rensetsu</a> · <a href="https://github.com/manami-project/anime-offline-database">Anime Offline Database</a></div>
  <div>iAnime · <a href="https://github.com/AdingApkgg/ianime">开源项目</a> · AGPL-3.0</div>
  {visible && <button className="back-top" aria-label="返回顶部" onClick={()=>window.scrollTo({top:0})}><ArrowUp size={18}/></button>}
  </footer>;
}
