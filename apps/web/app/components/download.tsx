import {useRef,useState,useEffect} from "react";
import {useBlocker} from "react-router";
import {Download,FileArchive,X} from "lucide-react";
import type {Line} from "../lib/library";
import type {readList} from "../lib/archive";
type List=ReturnType<typeof readList>;
export type DownloadState="packing"|"saved"|"stopped";
export function DownloadPanel({lines,title,episode,onDownload}:{
  lines:Line[];title:string;episode:string;onDownload:(state:DownloadState)=>void;
}) {
  const [open,setOpen]=useState(false),[index,setIndex]=useState(0);
  const [message,setMessage]=useState(""),[n,progress]=useState(0);
  const [loading,setLoading]=useState(false),[packing,setPacking]=useState(false);
  const [source,setSource]=useState<{manifest:string;list:List}>();
  const [variant,setVariant]=useState("");
  const [fallback,setFallback]=useState(false);
  const job=useRef<AbortController|null>(null);
  const line=lines[index]??lines[0];
  const list=source?.manifest===line.manifest?source.list:undefined;
  const waiting=loading||packing;
  const mp4=line.asset_key || line.quality==="MP4" || /\.mp4(?:$|[?#])/i.test(line.manifest);
  const name=(title+"-"+episode.split("/").at(-1)).replace(/[\\/:*?"<>|]/g,"_").slice(0,110);
  const [sid,setSid]=useState("");
  useEffect(()=>{if(open)setSid(crypto.randomUUID());},[open]);
  const href=line.asset_key?episode.replace("/anime/","/online/")+"/"+line.id+"/"+sid+".mp4":line.manifest;
  // 面板只控制清单读取。打包任务属于本集，收起或重新展开时继续使用原任务。
  useEffect(()=>{
    if(!open||mp4||list||packing)return;
    const c=new AbortController();
    setLoading(true);setMessage("");setFallback(false);progress(0);
    void import("../lib/archive").then(a=>a.playlist(new URL(line.manifest,location.origin).href,c.signal))
      .then(value=>{
        if(c.signal.aborted)return;
        setSource({manifest:line.manifest,list:value});
        setVariant(value.variants?.[0]?.url??"");setLoading(false);
      })
      .catch(e=>{if(!c.signal.aborted){setMessage(e.message||"读取失败");setLoading(false);}});
    return ()=>c.abort();
  },[line.manifest,open,mp4,list,packing]);
  useEffect(()=>()=>{job.current?.abort();job.current=null;},[]);
  const blocker=useBlocker(({currentLocation,nextLocation})=>
    !!job.current && currentLocation.pathname!==nextLocation.pathname);
  useEffect(()=>{
    if(blocker.state!=="blocked")return;
    if(job.current && !window.confirm("本集还在打包，离开会取消下载。确定离开？")){
      blocker.reset();
      return;
    }
    job.current?.abort();
    blocker.proceed();
  },[blocker]);
  useEffect(()=>{
    if(!packing)return;
    function warn(event:BeforeUnloadEvent){
      if(!job.current)return;
      event.preventDefault();
      event.returnValue=true;
    }
    window.addEventListener("beforeunload",warn);
    return ()=>window.removeEventListener("beforeunload",warn);
  },[packing]);
  async function start(picker=true){
    if(!list||waiting||job.current)return;
    const c=new AbortController();job.current=c;
    let saved=false;
    onDownload("packing");setPacking(true);progress(0);setMessage("可收起下载面板，打包期间请保留此页面");
    try{
      const a=await import("../lib/archive");
      c.signal.throwIfAborted();
      const out=await a.sink(name+".zip",undefined,picker).catch(e=>{
        if(picker && !c.signal.aborted && "showSaveFilePicker" in window)setFallback(true);
        throw e;
      });
      setFallback(false);
      let selected=list;
      if(variant){
        try {selected=await a.playlist(variant,c.signal);}
        catch(e){await out.abort();throw e;}
      }
      if(!selected.files){await out.abort();throw Error("多级清单无法离线打包");}
      await a.archive(selected,out,c.signal,progress);
      saved=true;
      setMessage("离线包已生成。解压后打开 index.m3u8 播放。");
    }catch(e){setMessage(c.signal.aborted || (e instanceof Error&&e.name==="AbortError")?"已取消":e instanceof Error?e.message:"打包失败，请换线重试");}
    finally{
      if(job.current===c){
        job.current=null;setPacking(false);
        onDownload(saved&&!c.signal.aborted?"saved":"stopped");
      }
    }
  }
  return <>
    <button aria-expanded={open} onClick={()=>setOpen(!open)}><Download size={16}/>下载</button>
    {!open&&message&&<small role="status">{packing?"打包中 · 已完成 "+n+" 段":message}</small>}
    {open&&<div className="download-box">
      <div className="between"><b>下载本集</b><button aria-label="关闭下载" onClick={()=>setOpen(false)}>{packing&&"收起"}<X size={15}/></button></div>
      <select aria-label="下载线路" disabled={waiting} value={index} onChange={e=>{setIndex(+e.target.value);setMessage("");setSource(undefined);}}>
        {lines.map((l,i)=><option value={i} key={l.id}>{l.name} · {l.alternateCut ? "合辑" : l.quality}</option>)}
      </select>
      {mp4?<a href={href} target="_blank" rel="noreferrer" download={name+".mp4"}><Download size={16}/>下载 MP4</a>:<>
        {list?.variants&&<select aria-label="下载清晰度" disabled={waiting} value={variant} onChange={e=>setVariant(e.target.value)}>
          {list.variants.map(v=><option value={v.url} key={v.url}>{v.label}</option>)}</select>}
        <p>仅在浏览器打包无保护的点播分片。请确认有权保存，切换页面会中止下载。</p>
        {packing?<button onClick={()=>job.current?.abort()}>取消下载</button>:
          <button disabled={waiting||!list} onClick={()=>void start()}><FileArchive size={16}/>{waiting?"读取清单中":"下载离线包"}</button>}
        {fallback&&!waiting&&list&&<button onClick={()=>void start(false)}>改用浏览器下载（上限 160 MB）</button>}
        {n>0&&<span> 已打包 {n} {list?.files&&"/ "+list.files.length} 段</span>}
      </>}
      <p role="status">{message}</p>
    </div>}
  </>;
}
