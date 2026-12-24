import {expect,test,setSystemTime} from "bun:test";
import webpush from "web-push";
import {community} from "../community";
import {readList} from "../app/lib/archive";
import {safeSubscription} from "../community/push";
import {randomBytes} from "node:crypto";

test("仅允许可完整离线播放的标准点播，拒绝受保护清单和异站分片",()=>{
  const url="https://media.example/media/episode/list.m3u8";
  const text="#EXTM3U\n#EXTINF:4,\n01.ts?id=1\n#EXT-X-ENDLIST";
  const list=readList(text,url);
  expect(list.files).toEqual(["https://media.example/media/episode/01.ts?id=1"]);
  expect(list.index).toContain("video-00000.ts");
  expect(list.index).not.toContain("id=1");
  for (const invalid of [text.replace("01.ts","https://example.org/1.ts"),text.replace("ENDLIST","FOO"),
    text.replace("#EXTINF","#EXT-X-KEY:METHOD=AES-128\n#EXTINF"),text.replace("01.ts","data:test")])
    expect(()=>readList(invalid,url)).toThrow();
});
test("账号与游客隔离，双端合并，审核前后可见性，回复、追更去重，登出及恢复码轮换",async()=>{
  let latest=1;
  const origin="https://anime.example";
  const upstream=(async(url:string,opts:RequestInit)=>{
    if(url.endsWith("stats"))return new Response("{}",{status:new Headers(opts.headers).get("authorization")==="Bearer moderator"?200:401});
    if(url.endsWith("series"))return Response.json([{slug:"sea-train",latest_episode:latest,title:"海风列车"}]);
    return Response.json({episodes:[{episode_key:"1"}]});
  }) as typeof fetch;
  let sent=0;
  const deliver=(async(url:string,options:RequestInit)=>{
    expect(url).toStartWith("https://fcm.googleapis.com/");
    expect(options.redirect).toBe("error");
    expect(options.body).toBeTruthy();sent++;
    return new Response(null,{status:sent===1?201:410});
  }) as typeof fetch;
  const app=community({api:"http://fixture",path:":memory:",origin,upstream,deliver});
  function session(){
    let owner="",cookie="";
    return async (route:string,body?:object,status=200,headers?:Record<string,string>)=>{
      const r=await app.run(new Request(origin+"/api/user/"+route,{method:body?"POST":"GET",
        headers:{origin,cookie,"content-type":"application/json",...headers},
        body:body?JSON.stringify({owner,...body}):undefined}),"test");
      const data=await r.json() as any;
      expect(r.status).toBe(status);
      if (r.headers.has("set-cookie")){
        const h=r.headers.get("set-cookie")!;
        expect(h).toContain("HttpOnly");expect(h).toContain("Secure");
        cookie=h.split(";")[0];owner=data.user?.id;
      }
      return data;
    };
  }
  const a=session(),b=session(),other=session(),guest=session();
  const creds={name:"test_one",password:"some-long-test-string"};
  const episode="/anime/sea-train/1";
  try {
    await guest("register",creds,403,{origin:"https://evil.example"});
    await guest("sync",{changes:[]},401);
    const registered=await a("register",creds);
    await guest("register",{...creds,name:"Test_one"},409);
    await b("login",creds);
    await other("register",{...creds,name:"reader2"});
    const op={op:"set",list:"follows",on:true,value:"sea-train"};
    await a("sync",{changes:[op,op]});
    await b("sync",{changes:[{...op,list:"favorites",value:episode}]});
    await a("sync",{changes:[{op:"set",list:"__proto__",value:"bad",on:true}]},400);
    const lib=(await a("me")).library;
    expect(lib.favorites).toEqual([episode]);expect(lib.follows).toEqual(["sea-train"]);
    expect((await other("me")).library.follows).toEqual([]);
    await app.scan();
    const sub={endpoint:"https://fcm.googleapis.com/fcm/send/example",keys:{
      p256dh:webpush.generateVAPIDKeys().publicKey,auth:randomBytes(16).toString("base64url")}};
    expect(safeSubscription(sub)).toBe(true);
    const chromium="https://jmt17.google.com/fcm/send/"+"abc-_123:".repeat(12);
    expect(safeSubscription({...sub,endpoint:chromium})).toBe(true);
    for(const endpoint of [chromium+"?next=abc",chromium.replace("send","other"),
      chromium.replace("google.com","google.com.invalid"),chromium.replace("https:","http:")])
      expect(safeSubscription({...sub,endpoint})).toBe(false);
    await a("push",{subscription:{...sub,endpoint:"https://fcm.googleapis.com.example/fcm/send/1"}},400);
    await a("push",{subscription:sub});
    await b("push-test",{},409);
    expect((await a("push-test",{})).state).toBe("waiting");
    await a("push-test",{},429);
    expect((await b("me")).pushTest).toBeNull();
    await a("push-receipt",{proof:"x".repeat(43),state:"shown"});
    await app.drain();
    expect(sent).toBe(0);
    expect((await a("me")).pushTest.state).toBe("waiting");
    latest=2;await app.scan();await app.scan();await app.drain();
    expect(sent).toBe(1);expect((await b("inbox")).length).toBe(1);
    await a("comments",{episode,body:"第一条"});
    const url="comments?episode="+episode,auth={authorization:"Bearer moderator"};
    expect((await guest(url)).items.length).toBe(0);
    await guest("moderation",undefined,401);
    await guest("moderation",undefined,403,{authorization:"Bearer wrong"});
    const c=(await guest("moderation",undefined,200,auth)).items[0];
    await other("comments",{episode,id:c.id,body:"冒用作者"},404);
    await guest("moderation",{id:c.id,state:"public",updated:c.updated},200,auth);
    expect((await guest(url)).items[0].body).toBe("第一条");
    await other("comments",{episode,body:"回复",parent:c.id});
    const reply=(await guest("moderation",undefined,200,auth)).items[0];
    await guest("moderation",{id:reply.id,state:"public",updated:reply.updated},200,auth);
    await app.drain();expect(sent).toBe(2);
    expect((await a("me")).subscribed).toBe(false);
    expect((await a("me")).pushTest).toBeNull();
    expect((await b("inbox")).length).toBe(2);
    await a("comments",{episode,id:c.id,body:"修改后重审"});
    expect((await guest(url)).items[0].quote).toBeNull();
    await guest("moderation",{id:c.id,state:"public",updated:c.updated},409,auth);
    await a("comments",{episode,id:c.id,remove:true});
    await a("logout",{});expect((await a("me")).user).toBeNull();
    const reset={name:creds.name,password:"a-long-new-password",recovery:registered.recovery};
    const next=await a("recover",reset);
    expect(next.recovery).not.toBe(registered.recovery);
    await guest("recover",reset,401);
    expect((await b("me")).user).toBeNull();
    expect((await a("me")).library.favorites).toEqual([episode]);
  } finally {app.close();}
},30000);

test("独立设备测试在锁屏等待期后发送一次，收到回执前只显示服务商接收",async()=>{
  const origin="http://127.0.0.1:34858";
  let sent=0;
  const deliver=(async()=>{sent++;return new Response(null,{status:201});}) as unknown as typeof fetch;
  const app=community({api:"http://fixture",origin,path:":memory:",deliver});
  let cookie="",owner="";
  async function call(path:string,input?:object){
    const res=await app.run(new Request(origin+"/api/user/"+path,{
      method:input?"POST":"GET",body:input?JSON.stringify({...input,owner}):undefined,
      headers:{cookie,origin,"content-type":"application/json"},
    }),"local");
    expect(res.status).toBe(200);
    const data=await res.json() as any;
    if(path==="register"){cookie=res.headers.get("set-cookie")!.split(";")[0];owner=data.user.id;}
    return data;
  }
  try {
    await call("register",{name:"push_reader",password:"push_test_password"});
    await call("push",{subscription:{endpoint:"https://jmt17.google.com/fcm/send/"+"A".repeat(152),
      keys:{p256dh:webpush.generateVAPIDKeys().publicKey,auth:randomBytes(16).toString("base64url")}}});
    const task=await call("push-test",{});
    setSystemTime(task.created+29000);await app.drain();expect(sent).toBe(0);
    setSystemTime(task.created+31000);await app.drain();await app.drain();expect(sent).toBe(1);
    expect((await call("me")).pushTest.state).toBe("accepted");
    await call("push-receipt",{proof:"a".repeat(43),state:"opened"});
    expect((await call("me")).pushTest.state).toBe("accepted");
    await call("push",{subscription:null});
    expect((await call("me")).pushTest).toBeNull();
  }finally{setSystemTime();app.close();}
},30000);
