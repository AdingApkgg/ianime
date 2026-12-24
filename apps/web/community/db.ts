import {Database} from "bun:sqlite";
import {randomBytes,createHash} from "node:crypto";

export function openState(path:string) {
  const db=new Database(path,{create:true,strict:true});
  db.exec(`
    PRAGMA busy_timeout=4000;
    PRAGMA foreign_keys=ON;
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS users(
      id TEXT PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE, password TEXT NOT NULL, recovery TEXT NOT NULL,
      library TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS sessions(
      hash TEXT PRIMARY KEY, uid TEXT NOT NULL REFERENCES users(id), expires INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS sessions_uid ON sessions(uid);
    CREATE TABLE IF NOT EXISTS comments(
      id INTEGER PRIMARY KEY, uid TEXT NOT NULL REFERENCES users(id), episode TEXT NOT NULL,
      parent INTEGER REFERENCES comments(id), body TEXT NOT NULL, state TEXT NOT NULL,
      updated INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS comments_episode ON comments(episode,id DESC);
    CREATE INDEX IF NOT EXISTS comments_state ON comments(state,updated);
    CREATE TABLE IF NOT EXISTS subscription(
      endpoint TEXT PRIMARY KEY, session TEXT NOT NULL REFERENCES sessions(hash) ON DELETE CASCADE,
      keys TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS push_test(
      session TEXT PRIMARY KEY REFERENCES sessions(hash) ON DELETE CASCADE,
      endpoint TEXT NOT NULL REFERENCES subscription(endpoint) ON DELETE CASCADE,
      proof TEXT UNIQUE NOT NULL, created INTEGER NOT NULL, state TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS config(k TEXT PRIMARY KEY,v TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS latest(slug TEXT PRIMARY KEY, ep INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS inbox(
      id INTEGER PRIMARY KEY, uid TEXT NOT NULL REFERENCES users(id), event TEXT NOT NULL,
      title TEXT NOT NULL, url TEXT NOT NULL, unread INTEGER NOT NULL DEFAULT 1, created INTEGER NOT NULL,
      UNIQUE(uid,event)
    );
    CREATE INDEX IF NOT EXISTS inbox_user ON inbox(uid,id DESC);
    CREATE TABLE IF NOT EXISTS delivery(
      notice INTEGER REFERENCES inbox(id), endpoint TEXT REFERENCES subscription(endpoint) ON DELETE CASCADE,
      tries INTEGER NOT NULL DEFAULT 0, next INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(notice,endpoint)
    );
  `);
  return db;
}
export type State=ReturnType<typeof openState>;
export const secret=()=>randomBytes(32).toString("base64url");
export const digest=(s:string)=>createHash("sha256").update(s).digest("hex");
export class Problem extends Error {
  constructor(public status:number,message:string){super(message);}
}
export function check(ok:unknown,status=400,message="请求格式不正确"):asserts ok {
  if (!ok) throw new Problem(status,message);
}
export function limits() {
  const windows=new Map<string,{end:number,n:number}>();
  return (key:string,max:number,seconds=60)=>{
    const now=Date.now();
    if (windows.size>=10000) {
      for (const [k,w] of windows) if (w.end<now) windows.delete(k);
      check(windows.size<10000,429,"请稍后再试");
    }
    let slot=windows.get(key);
    if (!slot || slot.end<=now) {
      slot={end:now+seconds*1000,n:0};windows.set(key,slot);
    }
    check(++slot.n<=max,429,"操作频繁，请稍后再试");
  };
}
export type User={id:string;name:string;library:string;version:number};
