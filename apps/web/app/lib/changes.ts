export type Progress = { key:string; time:number; updated:number; ended:boolean };
export type ListName = "follows"|"cast"|"favorites"|"likes";
export type Library = Record<ListName,string[]> & {
  history:Record<string,Progress>; episodes:Record<string,Progress>;
};
export type Change =
  | {op:"set"; list:ListName; value:string; on:boolean}
  | {op:"clear"; list:ListName|"history"}
  | {op:"progress"; slug:string; value:Progress};

export const blank = ():Library=>({follows:[],cast:[],favorites:[],likes:[],history:{},episodes:{}});
export const slugPattern=/^[a-z0-9][a-z0-9-]{0,99}$/;
export const episodePattern=/^\/anime\/[a-z0-9][a-z0-9-]{0,99}\/[1-9]\d{0,5}$/;
const lists=["follows","cast","favorites","likes"];

// 客户端乐观更新和服务端合并使用同一组操作。重放“设为收藏”不会翻转状态。
export function applyChange(lib:Library,c:Change,now=Date.now()):Library {
  const invalid=()=>{throw new Error("记录格式不正确");};
  if (!c || typeof c!=="object") return invalid();
  if (c.op==="progress") {
    const v=c.value;
    if (typeof c.slug!=="string" || !slugPattern.test(c.slug) || !v || typeof v.key!=="string" ||
      !/^[1-9]\d{0,5}$/.test(v.key) || !Number.isFinite(v.time) || v.time<0 || v.time>86400 ||
      typeof v.ended!=="boolean" || !Number.isSafeInteger(v.updated) || v.updated<0) return invalid();
    const path="/anime/"+c.slug+"/"+v.key;
    const p={key:v.key,updated:Math.min(now,v.updated),time:v.time,ended:v.ended};
    if ((lib.episodes[path]?.updated??-1)>p.updated) return lib;
    const history=(lib.history[c.slug]?.updated??-1)>p.updated ? lib.history : {...lib.history,[c.slug]:p};
    return {...lib,history,episodes:{...lib.episodes,[path]:p}};
  }
  if (c.op==="clear" && c.list==="history") return {...lib,history:{},episodes:{}};
  if (!lists.includes(c.list)) return invalid();
  if (c.op==="clear") return {...lib,[c.list]:[]};
  if (c.op!=="set" || typeof c.value!=="string" || typeof c.on!=="boolean") return invalid();
  const {list,value,on}=c;
  if (list==="cast" ? !/^[^/?#\\\x00-\x1f]{1,100}$/.test(value)
    : !(list==="follows"?slugPattern:episodePattern).test(value)) return invalid();
  const old=lib[list];
  if (old.includes(value)===on) return lib;
  return {...lib,[list]:on ? list==="follows" ? [...old,value]:[value,...old] : old.filter(x=>x!==value)};
}
