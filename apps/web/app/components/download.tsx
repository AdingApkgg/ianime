import {useRef,useState,useEffect} from "react";
import {Download,FileArchive,X} from "lucide-react";
import type {Line} from "../lib/library";
import type {readList} from "../lib/archive";
type List=ReturnType<typeof readList>;
export function DownloadPanel({lines,title,episode}:{lines:Line[];title:string;episode:string}) {
  const [open,setOpen]=useState(false),[index,setIndex]=useState(0);
  const [message,setMessage]=useState(""),[n,progress]=useState(0);
  const [waiting,setWaiting]=useState(false),[list,setList]=useState<List>();
  const [variant,setVariant]=useState("");
  const [fallback,setFallback]=useState(false);
  const job=useRef<AbortController|null>(null);
  const line=lines[index]??lines[0];
  const mp4=line.asset_key || line.quality==="MP4" || /\.mp4(?:$|[?#])/i.test(line.manifest);
  const name=(title+"-"+episode.split("/").at(-1)).replace(/[\\/:*?"<>|]/g,"_").slice(0,110);
  const [sid,setSid]=useState("");
  useEffect(()=>{if(open)setSid(crypto.randomUUID());},[open]);
  const href=line.asset_key?episode.replace("/anime/","/online/")+"/"+line.id+"/"+sid+".mp4":line.manifest;
  useEffect(()=>{
    if(!open||mp4)return;
    const c=new AbortController();
    job.current=c;setList(undefined);setWaiting(true);setMessage("");setFallback(false);progress(0);
    void import("../lib/archive").then(a=>a.playlist(new URL(line.manifest,location.origin).href,c.signal))
      .then(value=>{if(!c.signal.aborted){setList(value);setVariant(value.variants?.[0]?.url??"");}})
      .catch(e=>{if(!c.signal.aborted)setMessage(e.message||"读取失败");})
      .finally(()=>{if(!c.signal.aborted)setWaiting(false);});
    return ()=>{c.abort();job.current?.abort();};
  },[line.manifest,open,mp4]);
  async function start(picker=true){
    if(!list||waiting)return;
    const c=new AbortController();job.current=c;
    setWaiting(true);progress(0);setMessage("打包期间请保留此页面");
    try{
      const a=await import("../lib/archive");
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
      setMessage("离线包已生成。解压后打开 index.m3u8 播放。");
    }catch(e){setMessage(c.signal.aborted || (e instanceof Error&&e.name==="AbortError")?"已取消":e instanceof Error?e.message:"打包失败，请换线重试");}
    finally{setWaiting(false);}
  }
  return <>
    <button aria-expanded={open} onClick={()=>setOpen(!open)}><Download size={16}/>下载</button>
    {open&&<div className="download-box">
      <div className="between"><b>下载本集</b><button aria-label="关闭下载" onClick={()=>setOpen(false)}><X size={15}/></button></div>
      <select aria-label="下载线路" disabled={waiting} value={index} onChange={e=>{setIndex(+e.target.value);setMessage("");setList(undefined);}}>
        {lines.map((l,i)=><option value={i} key={l.id}>{l.name} · {l.quality}</option>)}
      </select>
      {mp4?<a href={href} target="_blank" rel="noreferrer" download={name+".mp4"}><Download size={16}/>下载 MP4</a>:<>
        {list?.variants&&<select aria-label="下载清晰度" disabled={waiting} value={variant} onChange={e=>setVariant(e.target.value)}>
          {list.variants.map(v=><option value={v.url} key={v.url}>{v.label}</option>)}</select>}
        <p>仅在浏览器打包无保护的点播分片。请确认有权保存，切换页面会中止下载。</p>
        {waiting&&list?<button onClick={()=>job.current?.abort()}>取消下载</button>:
          <button disabled={waiting||!list} onClick={()=>void start()}><FileArchive size={16}/>{waiting?"读取清单中":"下载离线包"}</button>}
        {fallback&&!waiting&&list&&<button onClick={()=>void start(false)}>改用浏览器下载（上限 160 MB）</button>}
        {n>0&&<span> 已打包 {n} {list?.files&&"/ "+list.files.length} 段</span>}
      </>}
      <p role="status">{message}</p>
    </div>}
  </>;
}
