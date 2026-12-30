import {messagePath} from "../app/lib/url-index.server";
import {openState,check,Problem,limits,secret,digest,type User} from "./db";
import {createPush} from "./push";
import {comments} from "./comments";
import {applyChange,blank,episodePattern,type Change} from "../app/lib/changes";

type Config={path:string;origin:string;api:string;upstream?:typeof fetch;deliver?:typeof fetch};
const lifetime=30*86400;
const hashPassword=(s:string)=>Bun.password.hash(s,{algorithm:"argon2id",memoryCost:19456,timeCost:3});
const invalid="账号或凭据不正确";
const retry="请稍后重试";
export function community({path,origin,api,upstream=fetch,deliver}:Config) {
  const db=openState(path);
  const push=createPush(db,origin,deliver);
  const thread=comments(db,push);
  const limit=limits();
  const secure=origin.startsWith("https:");
  const cookie=secure?"__Host-ianime":"ianime_dev";
  const setCookie=(s:string)=>cookie+"="+s+"; Path=/; HttpOnly; SameSite=Lax; Max-Age="+(s?lifetime:0)+(secure?"; Secure":"");
  const dummy=hashPassword(secret());
  let working=0;
  function json(data:unknown,session?:string,status=200) {
    const headers=new Headers({"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"});
    if (session!==undefined) headers.set("Set-Cookie",setCookie(session));
    return Response.json(data,{status,headers});
  }
  function profile(u:User,session:string) {
    const unread=db.query<{n:number},[string]>("SELECT count(*) n FROM inbox WHERE uid=? AND unread=1").get(u.id)!.n;
    return {user:{id:u.id,name:u.name},library:JSON.parse(u.library),version:u.version,unread,
      publicKey:push.publicKey,subscribed:!!db.query("SELECT 1 FROM subscription WHERE session=?").get(session),
      pushTest:push.testState(session)};
  }
  async function handle(request:Request,ip:string) {
    const {pathname,searchParams:q}=new URL(request.url);
    const route=pathname.slice("/api/user/".length);
    const write=request.method==="POST";
    check(write || request.method==="GET",405);
    const source=request.headers.get("origin");
    check(!source || source===origin,403);
    const site=request.headers.get("sec-fetch-site");
    check(!site || ["same-origin","none"].includes(site),403);
    if (write) check(source===origin && request.headers.get("content-type")?.split(";")[0]==="application/json",403);
    const input=write?await request.json().catch(()=>null):{};
    check(input && typeof input==="object" && !Array.isArray(input));
    const token=request.headers.get("cookie")?.split(/;\s*/).find(x=>x.startsWith(cookie+"="))?.slice(cookie.length+1);
    const session=digest(token??"");
    const u=token && db.query<User,[string,number]>(`SELECT u.id,u.name,u.library,u.version FROM sessions s
      JOIN users u ON s.uid=u.id WHERE s.hash=? AND expires>?`).get(session,Date.now());
    if (!write && route==="me") return json(u?profile(u,session):{user:null});
    if (write && route==="logout") {
      if (u) check(input.owner===u.id,409,"账号已变更，请刷新页面");
      db.run("DELETE FROM sessions WHERE hash=?",[session]);return json({ok:true},"");
    }
    if (write && ["register","login","recover","password"].includes(route)) {
      const name=route==="password" && u?u.name:input.name;
      const {password}=input;
      check(typeof name==="string" && /^[A-Za-z0-9_\u4e00-\u9fff]{3,24}$/.test(name),400,"用户名支持 3 至 24 个汉字、字母、数字或下划线");
      check(typeof password==="string" && password.length>=10 && password.length<=128,400,"密码需要 10 至 128 个字符");
      check(route!=="password" || (u && input.owner===u.id),401);
      limit("auth/"+ip,18);limit("user/"+name.toLowerCase(),12);
      if (route==="register") limit("join/"+ip,6,3600);
      check(working<4,429,retry);working++;
      try {
        const old=db.query<User&{password:string;recovery:string},[string]>("SELECT * FROM users WHERE name=? COLLATE NOCASE").get(name);
        if (route==="register") check(!old,409,"用户名已被使用");
        else {
          const credential=route==="recover"?input.recovery:route==="password"?input.previous:password;
          check(typeof credential==="string" && credential.length<=128,401,invalid);
          const ok=await Bun.password.verify(credential,old?(route==="recover"?old.recovery:old.password):await dummy);
          check(ok && old,401,invalid);
        }
        const id=old?.id??crypto.randomUUID();
        const recovery=route==="login"?undefined:secret();
        const passHash=recovery?await hashPassword(password):"";
        const codeHash=recovery?await hashPassword(recovery):"";
        const next=secret();
        return db.transaction(()=>{
          if (old) {
            check(db.query("SELECT 1 FROM users WHERE id=? AND password=?").get(id,old.password),409,retry);
            if (recovery) {
              db.run("UPDATE users SET password=?,recovery=? WHERE id=?",[passHash,codeHash,id]);
              db.run("DELETE FROM sessions WHERE uid=?",[id]);
            }
          } else {
            check(db.run("INSERT OR IGNORE INTO users(id,name,password,recovery,library,created) VALUES(?,?,?,?,?,?)",
              [id,name,passHash,codeHash,JSON.stringify(blank()),Date.now()]).changes,409,"用户名已被使用");
          }
          db.run("DELETE FROM sessions WHERE hash=? OR expires<=?",[session,Date.now()]);
          db.run("INSERT INTO sessions VALUES(?,?,?)",[digest(next),id,Date.now()+lifetime*1000]);
          const current=db.query<User,[string]>("SELECT * FROM users WHERE id=?").get(id)!;
          return json({...profile(current,digest(next)),recovery},next);
        })();
      } finally {working--;}
    }
    const before=Number(q.get("before")||Number.MAX_SAFE_INTEGER);
    check(Number.isSafeInteger(before) && before>0);
    if (route==="moderation") {
      limit("admin/"+ip,60);
      const authorization=request.headers.get("authorization");
      check(authorization?.startsWith("Bearer "),401);
      const result=await upstream(api+"/api/admin/stats",{headers:{authorization:authorization!},redirect:"error",signal:AbortSignal.timeout(6000)});
      await result.body?.cancel();
      check(result.status===200,403,"管理凭据无效");
      if (!write) {
        const page=thread.queue(q.get("state")||"pending",before);
        const items=page.items.map(item=>{
          const row=item as {episode:string};
          return {...row,href:messagePath(row.episode+"#comments")};
        });
        return json({...page,items});
      }
      thread.moderate(input.id,input.state,input.updated);
      return json({ok:true});
    }
    if (route==="comments" && !write) return json(thread.page(q.get("episode")||"",u?u.id:"",before));
    check(u,401,"请重新登录");
    if (route==="push-receipt" && write) {
      limit("receipt/"+u.id,30);
      push.receipt(session,input.proof,input.state);
      return json({ok:true});
    }
    if (write) check(input.owner===u.id,409,"账号已变更，请刷新页面");
    if (route==="push-test" && write) {
      limit("test/"+u.id,5,3600);
      return json(push.scheduleTest(session));
    }
    if (route==="sync" && write) {
      limit("sync/"+u.id,150);
      check(Array.isArray(input.changes) && input.changes.length>0 && input.changes.length<=150);
      const changes:Change[]=input.changes;
      // 读取请求正文时可能有另一设备写入，事务内重新取最新版本。
      return db.transaction(()=>{
        const current=db.query<User,[string]>("SELECT * FROM users WHERE id=?").get(u.id)!;
        let library=JSON.parse(current.library);
        try {for (const c of changes) library=applyChange(library,c);} catch {throw new Problem(400,"同步记录无效");}
        const encoded=JSON.stringify(library);
        check(Buffer.byteLength(encoded)<2_000_000,413,"记录已满，请清理观看历史");
        db.run("UPDATE users SET library=?,version=version+1 WHERE id=?",[encoded,u.id]);
        return json({library,version:current.version+1});
      })();
    }
    if (route==="comments" && write) {
      limit("post/"+u.id,10);limit("thread/"+ip,45);
      check(typeof input.episode==="string" && episodePattern.test(input.episode));
      if (input.id===undefined) {
        const slug=input.episode.split("/")[2],key=input.episode.split("/")[3];
        const r=await upstream(api+"/api/v1/series/"+slug,{signal:AbortSignal.timeout(5000)});
        check(r.ok && (await r.json() as {episodes:{episode_key:string}[]}).episodes.some(e=>e.episode_key===key),404,"分集不可用");
      }
      thread.change(u.id,input);
      return json({ok:true});
    }
    if (route==="inbox") {
      if (write) db.run("UPDATE inbox SET unread=0 WHERE uid=?",[u.id]);
      const rows=db.query<{id:number;title:string;url:string;unread:number;created:number},[string]>(
        "SELECT id,title,url,unread,created FROM inbox WHERE uid=? ORDER BY id DESC LIMIT 50").all(u.id);
      return json(rows.map(item=>({...item,url:messagePath(item.url)})));
    }
    if (route==="push" && write) {
      limit("push/"+u.id,10);
      if (input.subscription===null) db.run("DELETE FROM subscription WHERE session=?",[session]);
      else push.subscribe(session,input.subscription);
      return json({ok:true});
    }
    throw new Problem(404,"无此功能");
  }
  async function run(request:Request,ip:string) {
    try {return await handle(request,ip);} catch(e) {
      if (e instanceof Problem) return json({error:e.message},undefined,e.status);
      console.warn("社区服务请求失败",e instanceof Error?e.name:"error");
      return json({error:"暂时无法处理，请稍后重试"},undefined,503);
    }
  }
  async function scan() {
    db.run("DELETE FROM sessions WHERE expires<=?",[Date.now()]);
    if (!db.query("SELECT 1 FROM users LIMIT 1").get()) return;
    const r=await upstream(api+"/api/v1/series",{signal:AbortSignal.timeout(8000)});
    if (r.ok) push.update(await r.json() as Parameters<typeof push.update>[0]);
  }
  return {run,scan,drain:push.drain,close:()=>db.close()};
}
