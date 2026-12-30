import {Link} from "react-router";
import {Tags, Tv, CalendarDays} from "lucide-react";
import {PageIntro} from "../components/discovery";
import {collection} from "../lib/popular.server";
import type {Route} from "./+types/genres";

export async function loader() {
  const rows=await collection();
  const totals=(get:(r:typeof rows[number])=>string[],years=false)=>{
    const counts=new Map<string,number>();
    for (const r of rows) for(const name of new Set(get(r))) if(name) counts.set(name,(counts.get(name)??0)+1);
    return [...counts].sort(([a,x],[b,y])=>years?Number(b)-Number(a):y-x);
  };
  return {count:rows.length,offline:rows[0]?.offline,tag:totals(r=>[...r.tags,...r.live?.tags??[]]),
    platform:totals(r=>r.platforms??[]),year:totals(r=>r.year==null?[]:[String(r.year)],true)};
}
export const meta=()=>[{title:"分类浏览 · iAnime"}];
export default function Genres({loaderData:data}:Route.ComponentProps) {
  return <div className="wrap discovery">
    <PageIntro title="分类浏览" hint={"从 "+data.count+" 部日漫中，按题材、放送平台或年份探索。"}>
      <Link to="/library" className="secondary">全部番剧</Link>
    </PageIntro>
    {([["tag","热门标签",Tags],["platform","放送平台",Tv],["year","首播年份",CalendarDays]] as const)
      .map(([key,title,Icon])=><section className="surface" key={key}>
        <div className="section-title"><Icon size={20}/><h2>{title}</h2><small>{data[key].length}</small></div>
        {data[key].length?<div className="facet-tiles">{data[key].map(([label,count])=>
          <Link key={label} to={"/?"+new URLSearchParams({[key]:label})}>
            <b>{label}</b><small>{count} 部</small>
          </Link>)}</div>:<p>暂未收录{title}资料</p>}
      </section>)}
  </div>;
}
