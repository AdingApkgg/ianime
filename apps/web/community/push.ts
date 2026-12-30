import {messagePath} from "../app/lib/url-index.server";
import webpush from "web-push";
import type {State} from "./db";
import {check,secret} from "./db";
import {slugPattern} from "../app/lib/changes";

export function safeSubscription(sub:webpush.PushSubscription) {
  if (typeof sub?.endpoint!=="string" || sub.endpoint.length>2048) return false;
  let u:URL;
  try {u=new URL(sub.endpoint);} catch {return false;}
  // 订阅只指向浏览器厂商的 HTTPS 推送服务，不跟随跳转。
  return u.protocol==="https:" && !u.username && !u.password && !u.port && !u.hash &&
    ((u.hostname==="fcm.googleapis.com" && /^\/(fcm|wp)\//.test(u.pathname)) ||
      // Chromium 非正式构建会注册 Google 的 staging 端点。只认原订阅，绝不改写主机。
      (u.hostname==="jmt17.google.com" && !u.search && /^\/fcm\/send\/[\w:-]{32,512}$/.test(u.pathname)) ||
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
  // 本地回环开发地址是 HTTP，VAPID 联系地址必须使用 HTTPS 或 mailto。
  const vapidDetails={...keys,subject:origin.startsWith("https:")?origin:"https://github.com/AdingApkgg/ianime"};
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
      [uid,event,title,messagePath(url),Date.now()]);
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
  // 自测只绑定发起操作的设备。退出登录或换订阅后，外键级联取消待发任务。
  function testState(session:string) {
    return db.query<{created:number;state:string},[string,number]>(
      "SELECT created,state FROM push_test WHERE session=? AND created>?").get(session,Date.now()-600000);
  }
  function scheduleTest(session:string) {
    const last=testState(session);
    check(!last || last.created<=Date.now()-60000,429,"刚刚已安排测试，请稍后再试");
    const result=db.run(`INSERT OR REPLACE INTO push_test(session,endpoint,proof,created,state)
      SELECT session,endpoint,?,?,'waiting' FROM subscription WHERE session=?`,[secret(),Date.now(),session]);
    check(result.changes===1,409,"请先在本设备开启推送");
    return testState(session);
  }
  function receipt(session:string,proof:string,state:string) {
    check(typeof proof==="string" && proof.length===43 && (state==="shown" || state==="opened"));
    // 回执可以早于厂商 HTTP 响应，且后到的展示回执不能覆盖点击。
    db.run(`UPDATE push_test SET state=? WHERE session=? AND proof=? AND created>? AND state NOT IN ('waiting','opened')`,
      [state,session,proof,Date.now()-600000]);
  }
  type Target={endpoint:string;keys:string};
  async function send(j:Target,payload:object,ttl:number) {
    try {
      const sub={endpoint:j.endpoint,keys:JSON.parse(j.keys)};
      if (!safeSubscription(sub)) return 400;
      const request=webpush.generateRequestDetails(sub,JSON.stringify(payload),{TTL:ttl,vapidDetails,urgency:ttl===120?"high":"normal"});
      const res=await deliver(j.endpoint,{method:"POST",redirect:"error",headers:request.headers as HeadersInit,
        body:request.body as BodyInit,signal:AbortSignal.timeout(15000)});
      await res.body?.cancel();
      return res.status;
    } catch {return 0;}
  }
  async function runTest() {
    const now=Date.now();
    db.run("DELETE FROM push_test WHERE created<=?",[now-600000]);
    db.run("UPDATE push_test SET state='failed' WHERE state IN ('waiting','sending') AND created<?",[now-120000]);
    const task=db.query<Target & {proof:string},[number,number]>(`SELECT t.endpoint,s.keys,t.proof
      FROM push_test t JOIN subscription s ON s.endpoint=t.endpoint AND s.session=t.session
      JOIN sessions a ON a.hash=t.session WHERE a.expires>? AND t.state='waiting' AND t.created<=?
      ORDER BY t.created LIMIT 1`).get(now,now-30000);
    if(!task)return;
    if(!db.run("UPDATE push_test SET state='sending' WHERE proof=? AND state='waiting'",[task.proof]).changes)return;
    const status=await send(task,{title:"锁屏通知测试 · "+new Date().toLocaleTimeString("zh-CN",{timeZone:"Asia/Shanghai"}),
      url:"/account",id:"test",proof:task.proof},120);
    if(status===404 || status===410)db.run("DELETE FROM subscription WHERE endpoint=? AND endpoint IN (SELECT endpoint FROM push_test WHERE proof=?)",[task.endpoint,task.proof]);
    else db.run("UPDATE push_test SET state=? WHERE proof=? AND state='sending'",
      [status>=200&&status<300?"accepted":"failed",task.proof]);
    return status;
  }
  let busy=false,pausedUntil=0;
  async function drain() {
    if (busy || Date.now()<pausedUntil) return;
    busy=true;
    try {
      const status=await runTest();
      if(status===429 || status===503){pausedUntil=Date.now()+300000;return;}
      const jobs=db.query<{id:number;endpoint:string;keys:string;tries:number;title:string;url:string},[number,number]>(
        `SELECT i.id,s.endpoint,s.keys,d.tries,i.title,i.url FROM delivery d JOIN inbox i ON i.id=d.notice
        JOIN subscription s ON s.endpoint=d.endpoint JOIN sessions a ON a.hash=s.session AND a.uid=i.uid
        WHERE d.next<=? AND a.expires>? ORDER BY i.id LIMIT 12`).all(Date.now(),Date.now());
      for (const j of jobs) {
        if (!db.query("SELECT 1 FROM delivery WHERE notice=? AND endpoint=?").get(j.id,j.endpoint)) continue;
        const status=await send(j,{title:j.title,url:messagePath(j.url),id:j.id},3600);
        if (status===429 || status===503) {
          pausedUntil=Date.now()+300000;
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
  return {publicKey:keys.publicKey,subscribe,notify,update,drain,testState,scheduleTest,receipt};
}
