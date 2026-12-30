import {Zip,ZipPassThrough,strToU8} from "fflate";

function resource(value:string,base:string) {
  const url=new URL(value,base),parent=new URL(base);
  // 两个短篇的上游含临时参数。只取当前清单的原始分片，归档索引仅保留本地文件名。
  if (typeof location!=="undefined" && parent.origin===location.origin &&
      /^\/media\/chapters\/[a-f0-9]{64}\.m3u8$/.test(parent.pathname) && !parent.search && !parent.hash &&
      /^https:\/\/(?:xgplay4\.dibgrt\.com|vip\.dytt-hot\.com)\/[A-Za-z0-9_./-]+\.ts(?:\?[^#\s\\]+)?$/.test(value) &&
      url.href===value) return url.href;
  // 合并话和核对过的剪辑版使用站内清单，分片仍在原 CDN。路径规则与清单生成器一致。
  if (typeof location!=="undefined" && parent.origin===location.origin &&
      /^\/media\/editions\/[a-f0-9]{64}\.m3u8$/.test(parent.pathname) && !parent.search && !parent.hash &&
      !parent.username && !parent.password && url.href===value &&
      (/^https:\/\/(?:vip\.lz-cdn17\.com|vip1\.lz-cdn\.com|lzcdnv8\.com)\/[A-Za-z0-9_/-]+\/[a-f0-9]{17}\.ts$/.test(value) ||
       /^https:\/\/cdn4\.ryplay4\.com\/\d{8}\/\d{5}_[a-f0-9]{8}\/\d{4}k\/hls\/[a-f0-9]{32}\.ts$/.test(value))) return url.href;
  if (url.origin!==parent.origin || url.username || url.password || !/^https?:$/.test(url.protocol) ||
    (typeof location!=="undefined" && url.origin===location.origin && !url.pathname.startsWith("/media/")))
    throw Error("此线路含跨站或非媒体分片，请换线下载");
  return url.href;
}
export function readList(text:string,base:string) {
  const rows=text.trim().split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
  if(rows[0]!=="#EXTM3U"||rows.length>35000)throw Error("无法识别播放清单");
  if(rows.some(s=>/^#EXT-X-(?:KEY|SESSION-KEY|MAP|BYTERANGE|PART|SKIP|GAP|MEDIA:|I-FRAME|DEFINE|PRELOAD)/.test(s)))
    throw Error("此线路带有保护或特殊分片，无法离线打包");
  const variants=rows.flatMap((s,i)=>{
    if(!s.startsWith("#EXT-X-STREAM-INF:"))return [];
    const next=rows[i+1];
    if(!next||next.startsWith("#"))throw Error("清晰度地址不完整");
    return [{label:s.match(/RESOLUTION=([0-9]+x[0-9]+)/)?.[1]??"画质 "+i,url:resource(next,base)}];
  });
  if(variants.length)return {variants};
  if(!rows.includes("#EXT-X-ENDLIST"))throw Error("只支持已完结的点播清单");
  const files:string[]=[];
  const index=rows.map((s,i)=>{
    if(s.startsWith("#")){
      if(/URI\s*=/i.test(s))throw Error("无法将外部引用写入离线清单");
      return s;
    }
    if(i===0 || !rows[i-1].startsWith("#EXTINF:"))throw Error("分片清单格式异常");
    files.push(resource(s,base));
    return part(files.length-1);
  }).join("\n")+"\n";
  if(!files.length || files.length>10000)throw Error("分片数量异常");
  return {files,index};
}
const part=(n:number)=>"video-"+String(n).padStart(5,"0")+".ts";
async function get(url:string,signal:AbortSignal) {
  const r=await fetch(url,{signal:AbortSignal.any([signal,AbortSignal.timeout(40000)]),credentials:"omit",referrerPolicy:"no-referrer",redirect:"error"});
  if(!r.ok||!r.body)throw Error("下载失败（"+r.status+"），请更换线路");
  return r;
}
export async function playlist(url:string,signal:AbortSignal) {
  const r=await get(url,signal);
  if(Number(r.headers.get("Content-Length"))>2e6)throw Error("播放清单过大");
  return readList(await r.text(),url);
}
type Output={write:(data:Uint8Array)=>Promise<void>;close:()=>Promise<void>;abort:()=>Promise<void>};
type Save=Window & {showSaveFilePicker?:(o:{suggestedName:string})=>Promise<{createWritable:()=>Promise<Output>}>};
export async function sink(name:string,cap=160*1024*1024,picker=true):Promise<Output> {
  const win=window as Save;
  if (picker && win.showSaveFilePicker) return (await win.showSaveFilePicker({suggestedName:name})).createWritable();
  const chunks:BlobPart[]=[];
  let bytes=0;
  return {
    async write(chunk){
      bytes+=chunk.length;
      if(bytes>cap) throw Error("当前浏览器离线包上限为 160 MB，请用支持直接写入文件的浏览器");
      chunks.push(chunk.slice().buffer);
    },
    async close(){
      const a=document.createElement("a");a.download=name;
      a.href=URL.createObjectURL(new Blob(chunks,{type:"application/zip"}));
      document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
    },
    async abort(){chunks.length=0;},
  };
}
export async function archive(list:{files:string[];index:string},out:Output,signal:AbortSignal,progress:(n:number)=>void) {
  const pending:Uint8Array[]=[];
  const zip=new Zip((err,chunk)=>{if(err)throw err;pending.push(chunk);});
  let bytes=0;
  async function flush(){
    signal.throwIfAborted();
    for (const chunk of pending.splice(0)) {
      bytes+=chunk.length;
      if(bytes>3.9e9)throw Error("离线包过大，请换较低清晰度");
      await out.write(chunk);
    }
  }
  try {
    const index=new ZipPassThrough("index.m3u8");zip.add(index);index.push(strToU8(list.index),true);
    await flush();
    for(let i=0;i<list.files.length;i++){
      const r=await get(list.files[i],signal);
      const file=new ZipPassThrough(part(i));zip.add(file);
      const reader=r.body!.getReader();
      let size=0;
      try {
        for(;;){
          const {done,value}=await reader.read();
          if(done)break;
          if(!size && value.length && value[0]!==0x47)throw Error("此线路不是标准 TS 分片");
          size+=value.length;file.push(value);await flush();
        }
      } finally {await reader.cancel().catch(()=>{});}
      if(!size||size%188!==0)throw Error("分片不完整，已停止打包");
      file.push(new Uint8Array(0),true);await flush();progress(i+1);
    }
    zip.end();await flush();await out.close();
  } catch(e){zip.terminate();await out.abort().catch(()=>{});throw e;}
}
