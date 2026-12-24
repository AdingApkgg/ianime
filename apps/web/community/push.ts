import webpush from "web-push";
import type {State} from "./db";
import {check} from "./db";
import {slugPattern} from "../app/lib/changes";

export function safeSubscription(sub:webpush.PushSubscription) {
  if (typeof sub?.endpoint!=="string" || sub.endpoint.length>2048) return false;
  let u:URL;
  try {u=new URL(sub.endpoint);} catch {return false;}
  // 订阅只指向浏览器厂商的 HTTPS 推送服务，不跟随跳转。
  return u.protocol==="https:" && !u.username && !u.password && !u.port && !u.hash &&
    ((u.hostname==="fcm.googleapis.com" && /^\/(fcm|wp)\//.test(u.pathname)) ||
      (u.hostname==="updates.push.services.mozilla.com" && u.pathname.startsWith("/wpush/")) ||
      u.hostname==="web.push.apple.com" || /^[a-z0-9-]+\.notify\.windows\.com$/.test(u.hostname)) &&
    typeof sub.keys?.auth==="string" && /^[\w-]{22}$/.test(sub.keys.auth) &&
    typeof sub.keys?.p256dh==="string" && /^[\w-]{87}$/.test(sub.keys.p256dh);
}

export function createPush(db:State,origin:string,deliver:typeof fetch=fetch) {
  let config=db.query<{v:string},[]>("SELECT v FROM config WHERE k='vapid'").get();
  if (!config) {
    config={v:JSON.stringify(webpush.generateVAPIDKeys())};
    db.run("INSERT INTO config VALUES('vapid',?)",[config.v]);
  }
  const keys=JSON.parse(config.v) as webpush.VapidKeys;
  const vapidDetails={...keys,subject:origin};
  function subscribe(session:string,s:webpush.PushSubscription) {
    check(safeSubscription(s));
    try {webpush.generateRequestDetails(s,"{}",{vapidDetails});} catch {check(false,400,"订阅无效");}
    db.transaction(()=>{
      db.run("DELETE FROM subscription WHERE session=? OR endpoint=?",[session,s.endpoint]);
      db.run("INSERT INTO subscription VALUES(?,?,?)",[s.endpoint,session,JSON.stringify(s.keys)]);
    })();
  }
  function notify(uid:string,event:string,title:string,url:string) {
    const r=db.run("INSERT OR IGNORE INTO inbox(uid,event,title,url,created) VALUES(?,?,?,?,?)",
      [uid,event,title,url,Date.now()]);
    if (r.changes) db.run(`INSERT INTO delivery(notice,endpoint)
      SELECT ?,endpoint FROM subscription JOIN sessions ON session=hash WHERE uid=? AND expires>?`,
      [r.lastInsertRowid,uid,Date.now()]);
  }
  const update=db.transaction((rows:{slug:string;title:string;latest_episode:number}[])=>{
    const followers=new Map<string,string[]>();
    for (const {uid,slug} of db.query<{uid:string;slug:string},[]>(
      "SELECT u.id AS uid, f.value AS slug FROM users u,json_each(u.library, '$.follows') f").iterate()) {
      const ids=followers.get(slug)??[];ids.push(uid);followers.set(slug,ids);
    }
    const initialized=!!db.query("SELECT 1 FROM config WHERE k='initialized'").get();
    for (const {slug,title,latest_episode:ep} of rows) {
      if (!slugPattern.test(slug) || !Number.isSafeInteger(ep) || ep<1) continue;
      const last=db.query<{ep:number},[string]>("SELECT ep FROM latest WHERE slug=?").get(slug);
      if (last && ep<=last.ep) continue;
      db.run("INSERT OR REPLACE INTO latest VALUES(?,?)",[slug,ep]);
      if (last || initialized)
        for (const uid of followers.get(slug)??[]) notify(uid,slug+"/"+ep,title.slice(0,90)+" 更新至第 "+ep+" 集","/anime/"+slug+"/"+ep);
    }
    if (rows.length) db.run("INSERT OR IGNORE INTO config VALUES('initialized','1')");
  });
  let busy=false;
  async function drain() {
    if (busy) return;
    busy=true;
    try {
      const jobs=db.query<{id:number;endpoint:string;keys:string;tries:number;title:string;url:string},[number,number]>(
        `SELECT i.id,s.endpoint,s.keys,d.tries,i.title,i.url FROM delivery d JOIN inbox i ON i.id=d.notice
        JOIN subscription s ON s.endpoint=d.endpoint JOIN sessions a ON a.hash=s.session AND a.uid=i.uid
        WHERE d.next<=? AND a.expires>? ORDER BY i.id LIMIT 12`).all(Date.now(),Date.now());
      for (const j of jobs) {
        if (!db.query("SELECT 1 FROM delivery WHERE notice=? AND endpoint=?").get(j.id,j.endpoint)) continue;
        let status=0;
        try {
          const sub={endpoint:j.endpoint,keys:JSON.parse(j.keys)};
          if (!safeSubscription(sub)) continue;
          const request=webpush.generateRequestDetails(sub,JSON.stringify({title:j.title,url:j.url,id:j.id}),
            {TTL:3600,vapidDetails});
          const res=await deliver(j.endpoint,{method:"POST",redirect:"error",headers:request.headers as HeadersInit,
            body:request.body as BodyInit,signal:AbortSignal.timeout(15000)});
          status=res.status;await res.body?.cancel();
        } catch { /* 仅保存退避次数，不记录推送地址、密钥或负载。 */ }
        if (status===429 || status===503) {
          db.run("UPDATE delivery SET next=MAX(next,?)",[Date.now()+300000]);
          break;
        }
        if ([404,410].includes(status)) db.run("DELETE FROM subscription WHERE endpoint=?",[j.endpoint]);
        else if ((status>=200 && status<300) || j.tries>=4 || [400,401,403].includes(status))
          db.run("DELETE FROM delivery WHERE notice=? AND endpoint=?",[j.id,j.endpoint]);
        else db.run("UPDATE delivery SET tries=tries+1,next=? WHERE notice=? AND endpoint=?",
          [Date.now()+60000*2**j.tries,j.id,j.endpoint]);
      }
    } finally {busy=false;}
  }
  return {publicKey:keys.publicKey,subscribe,notify,update,drain};
}
