import type { Route } from "./+types/library";
import { Link, useSearchParams } from "react-router";
import { availableBoards, card, collection, ranked } from "../lib/popular.server";
import { useLibrary, watchPath, clock } from "../lib/library";
import { BoardTabs, Posters } from "../components/posters";

const pageSize = 24;
export async function loader({request}: Route.LoaderArgs) {
  const params = new URL(request.url).searchParams;
  const q = params.get("q")?.trim().toLowerCase() || "";
  const tab = params.get("tab");
  const all = await collection();
  const personal = tab==="following" || tab==="history";
  const play = tab==="history" || (!personal && params.get("play")==="1");
  const board = personal ? undefined : availableBoards.find(b=>b.key===params.get("board"));
  const matches = ranked(all,board).filter(r=>(!play || r.live) && (personal || !q ||
    [r.title,r.native,...r.tags,...r.live?.tags ?? [],String(r.year)].some(t=>t.toLowerCase().includes(q))));
  const pages = Math.max(1,Math.ceil(matches.length/pageSize));
  const page = Math.max(1,Math.min(pages,Math.floor(Number(params.get("page")) || 1)));
  return {items:(personal ? matches : matches.slice((page-1)*pageSize,page*pageSize)).map(card),
    page,pages,play,personal,count:matches.length,boards:availableBoards,board};
}
export const meta = () => [{title:"番剧库 · iAnime"}];
export default function Library({loaderData:data}: Route.ComponentProps) {
  const [params] = useSearchParams();
  const tab = params.get("tab");
  const q = params.get("q")?.trim() ?? "";
  const { follows, history } = useLibrary();
  const items = data.items.filter(s=>tab==="following" ? follows.includes(s.slug) : tab!=="history" || history[s.slug]);
  const url = (page:number,play=data.play) => {
    const next = new URLSearchParams(params);
    next.set("page",String(page));
    if (play) next.set("play","1"); else next.delete("play");
    return "/library?"+next;
  };
  return <section className="wrap library">
    <div className="section-title">
      <h1>{tab==="following" ? "我的追番" : tab==="history" ? "观看历史" : q ? "搜索 · "+q : "番剧库"}</h1>
      {!data.personal && <Link className="secondary ml-auto" to={url(1,!data.play)}>{data.play?"查看全部":"仅看可播"}</Link>}
    </div>
    {!data.personal && <>
      <BoardTabs library boards={data.boards} active={data.board} url={board=>{
        const next = new URLSearchParams(params);
        next.delete("page");
        if (board) next.set("board",board.key); else next.delete("board");
        return next.size ? "/library?"+next : "/library";
      }}/>
      <p className="result-count">共 {data.count} 部 · {data.board ? "按 Bangumi "+data.board.label+"排序" : "按收录顺序"}</p>
    </>}
    {tab==="history" ? <div className="gallery">{items.sort((a,b)=>history[b.slug].updated-history[a.slug].updated).map(s=>{
      const last=history[s.slug];
      return <Link key={s.slug} to={watchPath(s.slug,last.key)}>
        <img src={s.poster} alt="" loading="lazy"/><h3>{s.title}</h3>
        <p>第 {last.key} 集 · {last.ended ? "已看完本集" : "看到 "+clock(last.time)}</p>
      </Link>;
    })}</div> : <Posters items={items} board={data.board}/>}
    {!items.length && <div className="empty">{q?"没有找到相关番剧":"这里暂时为空"}
      <Link className="secondary" to="/">回首页看看</Link></div>}
    {!data.personal && data.pages>1 && <div className="pages">
      {data.page>1 && <Link to={url(data.page-1)}>上一页</Link>}
      {Array.from({length:data.pages},(_,i)=>i+1).filter(i=>i===1 || i===data.pages || Math.abs(i-data.page)<=1)
        .map(i=><Link key={i} to={url(i)} aria-current={data.page===i?"page":undefined}>{i}</Link>)}
      {data.page<data.pages && <Link to={url(data.page+1)}>下一页</Link>}
    </div>}
  </section>;
}
