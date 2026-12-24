import {check,type State} from "./db";
import {episodePattern} from "../app/lib/changes";
import type {createPush} from "./push";

type Row={id:number;uid:string;episode:string;body:string;state:string;parent:number|null;updated:number};
const columns="c.id,c.episode,c.body,c.state,c.parent,c.updated,u.name";
const from=" FROM comments c JOIN users u ON c.uid=u.id ";
export function comments(db:State,push:ReturnType<typeof createPush>) {
  const get=(id:number)=>db.query<Row,[number]>("SELECT * FROM comments WHERE id=?").get(id);
  function page(episode:string,uid:string,before:number) {
    check(episodePattern.test(episode));
    const rows=db.query(`SELECT ${columns},c.uid=? AS mine,p.body AS quote,a.name AS replyName ${from}
      LEFT JOIN comments p ON p.id=c.parent AND p.state='public' LEFT JOIN users a ON a.id=p.uid
      WHERE c.episode=? AND (c.state='public' OR (c.uid=? AND c.state IN ('pending','rejected')))
      AND c.id<? ORDER BY c.id DESC LIMIT 31`).all(uid,episode,uid,before);
    return {items:rows.slice(0,30),more:rows.length>30};
  }
  function queue(state:string,before:number) {
    check(["pending","public","rejected"].includes(state));
    const rows=db.query(`SELECT ${columns} ${from} WHERE c.state=? AND c.id<? ORDER BY c.id DESC LIMIT 31`).all(state,before);
    return {items:rows.slice(0,30),more:rows.length>30};
  }
  function change(uid:string,input:{id?:number;episode:string;body?:string;parent?:number;remove?:boolean}) {
    const {id,episode,parent}=input;
    check(typeof episode==="string" && episodePattern.test(episode));
    const body=typeof input.body==="string"?input.body.trim():"";
    if (!input.remove) check(body.length>=1 && body.length<=500,400,"评论限 1 至 500 字");
    if (id!==undefined) {
      check(Number.isSafeInteger(id));
      const old=get(id);
      check(old && old.uid===uid && old.episode===episode && old.state!=="removed",404,"评论不存在");
      db.run("UPDATE comments SET body=?, state=?, updated=? WHERE id=?",
        [input.remove?"":body,input.remove?"removed":"pending",Math.max(Date.now(),old.updated+1),id]);
    } else {
      check(!input.remove);
      if (parent!=null) {
        check(Number.isSafeInteger(parent));
        const target=get(parent);
        check(target?.episode===episode && target.state==="public",404,"回复对象已不可见");
      }
      db.run("INSERT INTO comments(uid,episode,parent,body,state,updated) VALUES(?,?,?,?,'pending',?)",
        [uid,episode,parent??null,body,Date.now()]);
    }
  }
  const moderate=db.transaction((id:number,state:string,updated:number)=>{
    check(Number.isSafeInteger(id) && Number.isSafeInteger(updated) && ["public","rejected"].includes(state));
    const old=get(id);
    check(old && old.state!=="removed" && old.updated===updated,409,"评论已变化，请刷新");
    db.run("UPDATE comments SET state=?,updated=? WHERE id=?",[state,Math.max(Date.now(),updated+1),id]);
    if (state!=="public") return;
    if (old.parent) {
      const parent=get(old.parent);
      if (parent?.state==="public" && parent.uid!==old.uid)
        push.notify(parent.uid,"reply/"+id,"你的评论有新回复",old.episode+"#comments");
    }
  });
  return {page,queue,change,moderate};
}
