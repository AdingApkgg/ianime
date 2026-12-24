import type {ReactNode} from "react";
import {ChevronRight, House} from "lucide-react";
import {Link} from "react-router";

export function Crumbs({title,parent}:{title:string;parent?:[string,string]}) {
  return <div className="crumbs" aria-label="面包屑">
    <Link to="/"><House size={14}/>首页</Link>
    {parent && <><ChevronRight size={14}/><Link to={parent[0]}>{parent[1]}</Link></>}
    <ChevronRight size={14}/><span aria-current="page">{title}</span>
  </div>;
}

export function PageIntro({title,hint,children,parent}:{title:string;hint:string;children?:ReactNode;parent?:[string,string]}) {
  return <>
    <Crumbs title={title} parent={parent}/>
    <div className="page-intro"><div><h1>{title}</h1><p>{hint}</p></div>{children}</div>
  </>;
}

export function Pagination({page,pages,to}:{page:number;pages:number;to:(p:number)=>string}) {
  if (pages<2) return null;
  return <div className="pages" role="navigation" aria-label="分页">
    {page>1 && <Link to={to(page-1)}>上一页</Link>}
    {Array.from({length:pages},(_,i)=>i+1).filter(n=>n===1 || n===pages || Math.abs(n-page)<2)
      .map(n=><Link key={n} to={to(n)} aria-current={n===page?"page":undefined}>{n}</Link>)}
    {page<pages && <Link to={to(page+1)}>下一页</Link>}
  </div>;
}
