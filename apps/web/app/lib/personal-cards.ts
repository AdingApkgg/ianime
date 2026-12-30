import {useEffect,useState} from "react";
import type {card} from "./popular.server";

type Card = ReturnType<typeof card>;

// 复用首页的私有查询。只交给本站作品标识，不发送观看时间或分集进度。
export function usePersonalCards(ids:string[]):{rows:Card[];loading:boolean;failed?:boolean} {
  const key=[...new Set(ids)].join(",");
  const [result,setResult]=useState<{key:string;rows:Card[];failed?:boolean}>();
  useEffect(()=>{
    if (!key) return;
    const controller=new AbortController();
    const {signal}=controller;
    async function load() {
      const rows:Card[]=[];
      const slugs=key.split(",");
      for (let i=0;i<slugs.length;i+=48) {
        const r=await fetch("/suggest?ids="+encodeURIComponent(slugs.slice(i,i+48).join(",")),{signal});
        if (!r.ok) throw new Error();
        rows.push(...await r.json());
      }
      if (!signal.aborted) setResult({key,rows});
    }
    void load().catch(()=>{if (!signal.aborted) setResult({key,rows:[],failed:true});});
    return ()=>controller.abort();
  },[key]);
  return !key ? {rows:[],loading:false} : result?.key===key ? {...result,loading:false} : {rows:[],loading:true};
}
