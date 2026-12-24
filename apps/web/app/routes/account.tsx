import {useEffect,useState} from "react";
import {Link,useSearchParams} from "react-router";
import {Bell,BellOff,Cloud,LogOut,KeyRound,UserRound,ShieldCheck,ChevronRight} from "lucide-react";
import {Crumbs} from "../components/discovery";
import {authenticate,communityRequest,importGuest,refreshAccount,useAccount,useLibrary} from "../lib/library";

export const meta=()=>[{title:"我的账号 · iAnime"},{name:"robots",content:"noindex"}];
type Message={id:number;title:string;url:string;created:number;unread:number};
const labels={login:"登录",register:"注册",recover:"找回密码",password:"修改密码"};
type Mode=keyof typeof labels;
const supported=()=>window.isSecureContext && "Notification" in window && "PushManager" in window && "serviceWorker" in navigator;
const testNotes={
  waiting:"已安排，约 30 至 45 秒后发送。现在可以锁屏。",
  sending:"正在发送测试通知。",
  accepted:"推送服务已接收，等待设备回执。",
  shown:"设备已调用系统通知，锁屏是否可见请在手机上确认。",
  opened:"已从这台设备的通知打开 iAnime。",
  failed:"发送失败或已超时，请检查网络和通知权限。",
};
const scope="/push-subscription/";
const blocked=()=>Notification.permission==="denied";
function keyBytes(value:string) {
  return Uint8Array.from(atob(value.replace(/-/g,"+").replace(/_/g,"/")),v=>v.charCodeAt(0));
}
async function pushRegistration() {
  const reg=await navigator.serviceWorker.register("/push-sw.js",{scope,updateViaCache:"none"});
  const worker=reg.installing??reg.waiting;
  if (!reg.active && worker) await new Promise<void>((ok,fail)=>{
    const t=setTimeout(()=>fail(Error("推送组件未就绪，请稍后再试")),12000);
    const ready=()=>{if (worker.state==="activated") {clearTimeout(t);ok();}};
    worker.addEventListener("statechange",ready);ready();
  });
  if (!reg.active) throw Error("推送组件未就绪，请稍后再试");
  return reg;
}
async function enablePush(reg:ServiceWorkerRegistration|undefined,publicKey:string) {
  if (!supported()) throw Error("当前浏览器不支持推送。iPhone 或 iPad 请从主屏幕打开 iAnime。");
  if (!reg) throw Error("推送组件未就绪，请刷新页面。");
  const denied="通知已被禁止。请在系统和浏览器的网站设置中允许 iAnime 发送通知。";
  if(blocked())throw Error(denied);
  const key=keyBytes(publicKey);
  let sub:PushSubscription;
  try {
    // 在点击事件里直接申请。已授权时不要再次弹窗或等待其他网络请求。
    if(Notification.permission!=="granted") {
      const permission=await Notification.requestPermission();
      if(permission!=="granted")throw Error(permission==="denied"?denied:"未选择允许，推送尚未开启。");
    }
    sub=await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:key});
  } catch(e) {
    const name=e instanceof Error?e.name:"";
    if (name==="InvalidStateError") {
      const old=await reg.pushManager.getSubscription();
      if(old)await old.unsubscribe();
      throw Error("浏览器保存了旧的订阅密钥。请再点一次开启推送。");
    }
    if (name==="NotAllowedError"||name==="AbortError") {
      if(blocked())throw Error(denied);
      throw Error("浏览器未能注册推送。请使用普通窗口，确认推送服务网络可用。iPhone 或 iPad 请从主屏幕打开。");
    }
    throw e;
  }
  await communityRequest("push",{subscription:sub.toJSON()});
}
export default function Account() {
  const {ready,user,unread,publicKey,status,subscribed,pushTest}=useAccount();
  const [worker,setWorker]=useState<ServiceWorkerRegistration>();
  const [device,setDevice]=useState<"loading"|"ready"|"off"|"missing"|"unavailable"|"error">("loading");
  const [feedback,setFeedback]=useState("");
  useEffect(()=>{
    let stale=false;
    setWorker(undefined);setFeedback("");setDevice("loading");
    if(!user || !publicKey)return;
    if(!supported()){setDevice("unavailable");return;}
    void pushRegistration().then(async reg=>{
      const sub=await reg.pushManager.getSubscription();
      if(stale)return;
      setWorker(reg);
      setDevice(subscribed?(sub && Notification.permission==="granted"?"ready":"missing"):"off");
    }).catch(()=>{if(!stale)setDevice("error");});
    return ()=>{stale=true;};
  },[user?.id,publicKey,subscribed]);
  useEffect(()=>{
    if(!pushTest || !["waiting","sending","accepted"].includes(pushTest.state))return;
    const timer=setInterval(()=>{if(!document.hidden)void refreshAccount();},5000);
    return ()=>clearInterval(timer);
  },[pushTest?.state]);
  useEffect(()=>{if(pushTest)setFeedback("");},[pushTest?.created,pushTest?.state]);
  const lib=useLibrary();
  const [mode,setMode]=useState<Mode>("login"),[form,setForm]=useState(false);
  const [notice,setNotice]=useState(""),[busy,setBusy]=useState(false),[code,setCode]=useState("");
  const [owner,setOwner]=useState("");
  const [messages,setMessages]=useState<Message[]>([]);
  const [q]=useSearchParams();
  const back=q.get("back")??"";
  useEffect(()=>{
    let cancelled=false;
    setMessages([]);
    if(user) void communityRequest<Message[]>("inbox").then(rows=>{if(!cancelled)setMessages(rows);}).catch(()=>{if(!cancelled)setNotice("无法加载通知，稍后请刷新。");});
    return ()=>{cancelled=true;};
  },[user?.id,unread]);
  async function run(fn:()=>Promise<void>) {
    if(busy)return;
    setBusy(true);setNotice("");
    try{await fn();}catch(e){setNotice(e instanceof Error?e.message:"暂时无法操作");}finally{setBusy(false);}
  }
  const current=user?"password":mode;
  const fields=<form key={current} className="account-form" onSubmit={e=>{
    e.preventDefault();
    const data=Object.fromEntries(new FormData(e.currentTarget));
    void run(async()=>{
      const recovery=await authenticate(current,data);
      setOwner(user?.name??String(data.name));setCode(recovery??"");setMode("login");setForm(false);
      setNotice(current==="password"?"密码已更新，其他设备已退出":"已登录，追番和进度会自动同步");
    });
  }}>
    {!user && <label>用户名<input name="name" autoComplete="username" minLength={3} maxLength={24} required placeholder="3 至 24 个汉字、字母、数字或下划线"/></label>}
    {current==="password"&&<label>原密码<input name="previous" type="password" autoComplete="current-password" required/></label>}
    {current==="recover"&&<label>恢复码<input name="recovery" type="password" autoComplete="off" required/></label>}
    <label>{current==="login"?"密码":"新密码"}<input type="password" name="password" autoComplete={current==="login"?"current-password":"new-password"}
      minLength={10} maxLength={128} required placeholder="至少 10 个字符"/></label>
    <button disabled={busy} className="primary">{labels[current]}<ChevronRight size={16}/></button>
  </form>;
  return <div className="wrap account-page">
    <Crumbs title="我的账号"/>
    {!ready?<p>正在读取账号…</p>:!user?<section className="identity auth-box">
      <div className="identity-heading"><span><UserRound size={24}/></span><div><h1>我的 iAnime</h1><p>在不同设备上接着看，也能收到新集提醒。</p></div></div>
      <div className="account-tabs">{(["login","register","recover"] as const).map(key=>
        <button key={key} aria-pressed={mode===key} onClick={()=>{setMode(key);setNotice("");}}>{labels[key]}</button>)}</div>
      {fields}
      <p role="status">{notice}</p>
      <small>iAnime 使用独立账号。注册后请妥善保存恢复码，访客记录可在登录后手动合并。</small>
    </section>:<>
      <section className="identity">
        <div className="identity-heading"><span><UserRound size={24}/></span><div><h1>{user.name}</h1>
          <p><Cloud size={15}/> {status||"已同步到 iAnime"}</p></div>
          <button disabled={busy} className="secondary" onClick={()=>void run(async()=>{
            if(status && status!=="同步中" && !confirm("仍有未同步的修改，确认退出？"))return;
            await authenticate("logout",{});setCode("");setForm(false);setNotice("已退出登录");
          })}><LogOut size={16}/>退出</button></div>
        <div className="account-stat">{[
          ["我的追番",lib.follows.length,"/library?tab=following"],["分集收藏",lib.favorites.length,"/library?tab=favorites"],
          ["观看历史",Object.keys(lib.history).length,"/library?tab=history"],["声优关注",lib.cast.length,"/cast"],
        ].map(([name,count,to])=><Link key={to} to={String(to)}><b>{count}</b>{name}</Link>)}</div>
        <div className="account-tools">
          <button className="secondary" onClick={()=>{importGuest();setNotice("已合并本机访客记录，原记录仍会保留。");}}>合并访客记录</button>
          <button className="secondary" onClick={()=>setForm(!form)}><KeyRound size={15}/>{form?"收起":"修改密码"}</button>
          {/^\/anime\/[a-z0-9-]+\/\d+$/.test(back)&&<Link to={back+"#comments"} className="primary">返回评论</Link>}
        </div>
        {form&&fields}
        <p role="status">{notice}</p>
        {code&&owner.toLowerCase()===user.name.toLowerCase()&&<div className="recovery"><b><ShieldCheck size={18}/>请保存恢复码</b>
          <p>仅显示一次。找回密码时需要它，请勿分享给他人。</p>
          <input aria-label="恢复码" readOnly value={code} onFocus={e=>e.target.select()}/>
          <button className="secondary" onClick={()=>setCode("")}>已保存</button></div>}
      </section>
      <section className="identity">
        <h2><Bell size={20}/>消息中心 {unread? "· "+unread+" 条未读":""}</h2>
        <p>追番更新或评论收到回复时，在这里查看。浏览器推送只在本设备开启。</p>
        <div className="account-tools">
          {device!=="ready"&&<button disabled={busy||device==="loading"} className="primary" onClick={()=>void run(async()=>{
            try {await enablePush(worker,publicKey!);setDevice("ready");await refreshAccount();setFeedback("已开启本设备推送");}
            catch(e){setFeedback(e instanceof Error?e.message:"开启失败，请稍后重试");}
          })}><Bell size={16}/>{device==="missing"?"重新订阅":"开启推送"}</button>}
          {subscribed&&<button disabled={busy} className="secondary" onClick={()=>void run(async()=>{
            await communityRequest("push",{subscription:null});
            await (await worker?.pushManager.getSubscription())?.unsubscribe().catch(()=>false);
            await refreshAccount();setFeedback("已关闭本设备推送");
          })}><BellOff size={16}/>关闭推送</button>}
          {subscribed&&device==="ready"&&<button disabled={busy||pushTest?.state==="waiting"||pushTest?.state==="sending"}
            className="primary" onClick={()=>void run(async()=>{
              try{await communityRequest("push-test",{});setFeedback("");await refreshAccount();}
              catch(e){setFeedback(e instanceof Error?e.message:"测试失败");}
            })}>30 秒后测试通知</button>}
          {worker&&subscribed&&<button disabled={busy} className="secondary" onClick={()=>void run(async()=>{
            try {
              await worker.showNotification("iAnime · 本机测试",{
                body:"此通知由本机发出，用于检查系统通知权限。",tag:"ianime-local",data:{url:"/account"},
              });
              setFeedback("已调用本机通知，请查看系统通知栏。这次检查不经过远程推送服务。");
            }catch{setFeedback("本机通知未能显示，请检查浏览器和系统的通知权限。");}
          })}>检查本机通知</button>}
          {!!unread&&<button className="secondary" onClick={()=>void run(async()=>{setMessages(await communityRequest("inbox",{}));await refreshAccount();})}>全部已读</button>}
        </div>
        {device==="unavailable"&&<p>浏览器暂不支持推送。iPhone 或 iPad 请将网站添加到主屏幕，从图标打开后再登录。</p>}
        {device==="missing"&&<p>本站保留了订阅，但浏览器的订阅或通知权限已失效。</p>}
        {device==="error"&&<p>推送组件加载失败，请刷新页面后重试。</p>}
        <p role="status">{feedback || (pushTest && testNotes[pushTest.state])}</p>
        {pushTest?.state==="accepted"&&<p>一分钟后仍未收到？先检查本机通知。如本机通知正常，可关闭推送再重新开启，重建此设备的订阅。</p>}
        {messages.map(m=><Link className="message-row" data-unread={!!m.unread} key={m.id} to={m.url}>
          {m.title}<small>{new Date(m.created).toLocaleDateString("zh-CN")}</small></Link>)}
        {!messages.length&&<p>暂无消息</p>}
      </section>
    </>}
  </div>;
}
