import {Link,useSearchParams} from "react-router";
import {Heart,Mic2} from "lucide-react";
import {PageIntro,Pagination} from "../components/discovery";
import {Posters} from "../components/posters";
import {castIndex,castTitles,collection,card} from "../lib/popular.server";
import {mark,useAccount,useLibrary} from "../lib/library";
import {paginate} from "../lib/library-filters";
import type {Route} from "./+types/cast";

export async function loader({params,request}:Route.LoaderArgs) {
  const search=new URL(request.url).searchParams;
  const page=Number(search.get("page"));
  if (params.name) {
    const ids=castTitles(params.name);
    if (!ids) throw new Response(null,{status:404});
    const roles=(await collection()).filter(r=>ids.has(r.id)).sort((a,b)=>(b.year??0)-(a.year??0) || b.score-a.score);
    const list=paginate(roles,page,36);
    return {name:params.name,offline:roles[0]?.offline,...list,items:list.items.map(card)};
  }
  const q=search.get("q")?.trim().normalize("NFKC").toLowerCase()??"";
  const list=paginate(castIndex.filter(p=>p.name.normalize("NFKC").toLowerCase().includes(q)),page,96);
  return {q,...list};
}
export const meta=({loaderData:data}:Route.MetaArgs)=>[{title:(data && "name" in data ? data.name+" · 参演番剧":"声优索引")+" · iAnime"}];
export default function Cast({loaderData:data}:Route.ComponentProps) {
  const {ready}=useAccount();
  const following=useLibrary().cast;
  const [params]=useSearchParams();
  const to=(n:number)=>{
    const next=new URLSearchParams(params);
    next.set("page",String(n));
    return "?"+next;
  };
  const pages=<Pagination page={data.page} pages={data.pages} to={to}/>;
  if ("name" in data) return <div className="wrap discovery">
    <PageIntro parent={["/cast","声优"]} title={data.name} hint={"收录 "+data.count+" 部参演番剧，按首播年份排列。"}>
      <button className="secondary" disabled={!ready} aria-pressed={following.includes(data.name)} onClick={()=>mark("cast",data.name)}>
        <Heart size={17}/>{following.includes(data.name)?"已关注":"关注声优"}
      </button>
    </PageIntro>
    <Posters items={data.items}/>{pages}
  </div>;
  return <div className="wrap discovery">
    <PageIntro title="声优索引" hint="按参演作品数排列，点击姓名查看作品。">
      <form className="cast-search" action="/cast">
        <input type="search" name="q" placeholder="搜索声优" aria-label="搜索声优" defaultValue={data.q} maxLength={60}/>
        <button className="primary">查找</button>
      </form>
    </PageIntro>
    <section className="surface"><div className="section-title"><Heart size={19}/><h2>关注的声优</h2></div>
      <div className="chips">{following.length?following.map(name=>
        <Link key={name} to={"/cast/"+encodeURIComponent(name)}>{name}</Link>):<p>关注声优后，可以在这里快速查看他们的作品。</p>}</div>
    </section>
    <section className="surface"><div className="section-title"><Mic2 size={19}/><h2>{data.q?"搜索结果":"人气声优"}</h2><small>{data.count} 人</small></div>
      <div className="chips">{data.items.map(p=>
        <Link key={p.name} to={"/cast/"+encodeURIComponent(p.name)}>{p.name} <small>{p.count}</small></Link>)}</div>
      {!data.count && <Link to="/cast">没有匹配到声优，返回全部</Link>}
      {pages}
    </section>
  </div>;
}
