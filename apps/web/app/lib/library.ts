import {useSyncExternalStore} from "react";
import {applyChange,blank,type Change,type Library,type Progress} from "./changes";
import type {components} from "./schema";
import type {LineTiming} from "./program-time";
export type {Progress} from "./changes";
export type Series=components["schemas"]["Series"];
export type Detail=components["schemas"]["Detail"];
export type Episode=components["schemas"]["Episode"] & {manualOnly?:true};
export type Line=components["schemas"]["PlaybackLine"] & {
  verifiedProgram?: true; timing?: LineTiming; alternateCut?: true; wrongEpisode?: string;
};

type Session={
  user:{id:string;name:string}|null;publicKey?:string;subscribed?:boolean;unread?:number;
  pushTest?:{created:number;state:"waiting"|"sending"|"accepted"|"failed"|"shown"|"opened"}|null;
  ready:boolean;status:string;
};
type Profile=Session & {library:Library;version:number;recovery?:string};
const initial:Session={user:null,ready:false,status:""};
const key="ianime:library:v1";
const empty=blank();
let account=initial,guest=empty,cloud=empty;
let previous:string|null|undefined;
let changes:Change[]=[],sending=false,timer:ReturnType<typeof setTimeout>|undefined;
let version=0,generation=0,reading=false;
const listeners=new Set<()=>void>();
function notify(){for(const cb of listeners)cb();}
function subscribe(cb:()=>void){listeners.add(cb);return ()=>{listeners.delete(cb);};}
function update(info:Partial<Session>){account={...account,...info};notify();}
export function useAccount(){return useSyncExternalStore(subscribe,()=>account,()=>initial);}
function local() {
  try {
    const saved=localStorage.getItem(key);
    if (previous!==saved) {
      const v=saved?JSON.parse(saved):null;
      guest=v?.history && v?.episodes && Array.isArray(v.follows)?{
        ...v,cast:Array.isArray(v.cast)?v.cast:[],favorites:Array.isArray(v.favorites)?v.favorites:[],
        likes:Array.isArray(v.likes)?v.likes:[],
      }:empty;
      previous=saved;
    }
  } catch { /* 存储不可用时只保存在内存。 */ }
  return guest;
}
// 身份确认前不显示访客历史，也不允许把登录用户的操作写到访客库。
const readLibrary=()=>!account.ready?empty:account.user?cloud:local();
export function useLibrary(){return useSyncExternalStore(subscribe,readLibrary,()=>empty);}
export class ApiError extends Error {constructor(message:string,public status:number){super(message);}}
export async function communityRequest<T>(path:string,body?:object,token?:string):Promise<T> {
  const headers=new Headers();
  if (body) headers.set("Content-Type","application/json");
  if (token) headers.set("Authorization","Bearer "+token);
  const r=await fetch("/api/user/"+path,{method:body?"POST":"GET",headers,credentials:"same-origin",
    body:body?JSON.stringify({...body,owner:account.user?.id}):undefined,
    cache:"no-store",keepalive:path==="sync",signal:AbortSignal.timeout(12000)});
  const data=await r.json().catch(()=>null);
  if (!r.ok || !data) throw new ApiError(data?.error??"暂时无法连接账号服务",r.status);
  return data;
}
function accept(data:Profile) {
  if (data.user?.id!==account.user?.id) {
    generation++;changes=[];version=0;cloud=empty;clearTimeout(timer);
  }
  if (data.user && (changes.length || data.version<version)) return;
  cloud=data.library??empty;version=data.version??0;
  account={user:data.user,unread:data.unread,subscribed:data.subscribed,publicKey:data.publicKey,pushTest:data.pushTest,ready:true,status:""};
  notify();
}
async function flush() {
  if (sending || !account.user || !changes.length) return;
  sending=true;
  const batch=changes.slice(0,80),epoch=generation;
  let delay=0;
  try {
    const result=await communityRequest<Profile>("sync",{changes:batch});
    if (generation!==epoch) return;
    changes.splice(0,batch.length);
    cloud=changes.reduce((lib,c)=>applyChange(lib,c),result.library);
    version=result.version;update({status:changes.length?"同步中":""});
  } catch (err) {
    if (epoch!==generation) return;
    if (err instanceof ApiError && [401,409].includes(err.status)) {
      accept({user:null} as Profile);void refreshAccount();
    } else {
      delay=err instanceof ApiError && err.status===429?61000:12000;
      update({status:err instanceof ApiError?err.message:"等待联网同步"});
    }
  } finally {
    sending=false;
    if (changes.length) schedule(delay);
  }
}
function schedule(ms:number){clearTimeout(timer);timer=setTimeout(()=>void flush(),ms);}
export async function refreshAccount() {
  if (reading || sending) return;
  if (changes.length) {await flush();return;}
  reading=true;
  const epoch=generation;
  try {
    let data:Profile;
    try {data=await communityRequest<Profile>("me");}
    catch(e) {
      // 网络切换可能中断首次 GET。只重试一次传输错误，不重试服务器拒绝或写入。
      if (!(e instanceof TypeError) || !navigator.onLine || epoch!==generation) throw e;
      await new Promise(resolve=>setTimeout(resolve,650));
      if (epoch!==generation)return;
      data=await communityRequest<Profile>("me");
    }
    if (epoch===generation) accept(data);
  } catch {
    // 只有服务端明确返回 user:null 才能进入访客态，避免从零起播并误写访客进度。
    if (epoch===generation) update({status:"暂时离线"});
  }
  finally {reading=false;}
}
export function bootstrap() {
  void refreshAccount();
  const focus=()=>{if (!document.hidden) void refreshAccount();else void flush();};
  const storage=(e:StorageEvent)=>{if (e.key===key)notify();if (e.key==="ianime:session")void refreshAccount();};
  const id=setInterval(focus,30000);
  document.addEventListener("visibilitychange",focus);
  window.addEventListener("storage",storage);
  window.addEventListener("pagehide",flush);
  window.addEventListener("online",focus);
  return ()=>{clearInterval(id);window.removeEventListener("storage",storage);
    window.removeEventListener("pagehide",flush);window.removeEventListener("online",focus);
    document.removeEventListener("visibilitychange",focus);};
}
export async function authenticate(path:string,body:object) {
  if (changes.length) {
    await flush();
    if (changes.length && path!=="logout") throw new Error("仍有记录待同步，请稍后重试");
  }
  generation++;
  const data=await communityRequest<Profile>(path,body);
  generation++;
  accept(path==="logout"?{user:null} as Profile:data);
  try {localStorage.setItem("ianime:session",String(Date.now()));} catch { /* 其他标签页可自行刷新 */ }
  return data.recovery;
}
function write(c:Change) {
  if (!account.ready) return;
  const value=applyChange(readLibrary(),c);
  if (account.user) {
    cloud=value;changes.push(c);update({status:"同步中"});
    if (c.op==="progress" && !c.value.ended) {
      if (changes.length===1) schedule(2500);
    } else schedule(60);
    return;
  }
  guest=value;
  try {const next=JSON.stringify(value);localStorage.setItem(key,next);previous=next;} catch { /* 访客仍可在本页操作 */ }
  notify();
}
export function importGuest() {
  if (!account.user) return;
  const lib=local();
  for (const list of ["follows","cast","favorites","likes"] as const)
    for(const value of lib[list]) if(!cloud[list].includes(value))write({op:"set",list,value,on:true});
  for(const [path,value] of Object.entries(lib.episodes)) {
    if ((cloud.episodes[path]?.updated??0)<value.updated)write({op:"progress",slug:path.split("/")[2],value});
  }
  schedule(0);
}
export type SavedKind="favorites"|"likes"|"cast";
export function toggle(slug:string){write({op:"set",list:"follows",value:slug,on:!readLibrary().follows.includes(slug)});}
export function mark(list:SavedKind,value:string){write({op:"set",list,value,on:!readLibrary()[list].includes(value)});}
export function clearPersonal(list:SavedKind|"history"){write({op:"clear",list});}
export function remember(slug:string,ep:string,time:number,ended:boolean){
  if (!Number.isFinite(time)||time<0 ||time>86400 || !/^[1-9]\d{0,5}$/.test(ep))return;
  write({op:"progress",slug,value:{key:ep,time,ended,updated:Date.now()}});
}
export const resumeAt = (slug: string, ep: string) => {
  const saved = readLibrary().episodes[watchPath(slug, ep)];
  return saved && !saved.ended ? saved.time : 0;
};
// 已同步的旧键保留原样。对外链接统一使用 urls.ts 的 playPath。
export const watchPath = (slug: string, ep: string) => "/anime/" + slug + "/" + ep;

export function adjacentEpisode(keys: string[], key: string, offset: -1 | 1) {
  if (!/^[1-9]\d{0,5}$/.test(key)) return;
  const target = String(Number(key) + offset);
  return target !== "0" && keys.includes(target) ? target : undefined;
}

export function resumeEpisode(keys: string[], last?: Progress, pending: string[] = []): {key:string | undefined; resume:boolean} {
  if (!last) return {key:pending.includes("1") ? "1" : keys[0], resume:false};
  // 看完的那集可能已下线，续播只要求目标集仍有入口。缺集时交给用户选集。
  const available = pending.length ? keys.concat(pending) : keys;
  const key = last.ended ? adjacentEpisode(available,last.key,1)
    : available.includes(last.key) ? last.key : undefined;
  return {key, resume:!!key};
}

export const clock = (s: number) => Math.floor(s / 60).toString().padStart(2, "0")
  + ":" + Math.floor(s % 60).toString().padStart(2, "0");
