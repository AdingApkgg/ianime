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
async function pushRegistration() {
  const reg=await navigator.serviceWorker.register("/push-sw.js",{scope:"/push-subscription/"});
  const worker=reg.installing??reg.waiting;
  if (!reg.active && worker) await new Promise<void>((ok,fail)=>{
    const t=setTimeout(()=>fail(Error("推送组件未就绪，请稍后再试")),12000);
    const ready=()=>{if (worker.state==="activated") {clearTimeout(t);ok();}};
    worker.addEventListener("statechange",ready);ready();
  });
  return reg;
}
async function changePush(enable:boolean,publicKey:string) {
  if (!enable) {
    await communityRequest("push",{subscription:null});
    if (supported()) await (await (await navigator.serviceWorker.getRegistration("/push-subscription/"))?.pushManager.getSubscription())?.unsubscribe();
    return;
  }
  if (!supported()) throw Error("当前浏览器不支持推送。iPhone 或 iPad 请先添加到主屏幕并从图标打开。");
  if (await Notification.requestPermission()!=="granted") throw Error("未获得通知权限，可在浏览器的网站设置中开启。");
  const reg=await pushRegistration();
  const sub=await reg.pushManager.getSubscription()??await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:publicKey});
  await communityRequest("push",{subscription:sub.toJSON()});
}
export default function Account() {
  const {ready,user,unread,publicKey,status,subscribed}=useAccount();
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
          <button disabled={busy} className="primary" onClick={()=>void run(async()=>{
            await changePush(!subscribed,publicKey!);await refreshAccount();
            setNotice(subscribed?"已关闭本设备推送":"已开启本设备推送");
          })}>{subscribed?<><BellOff size={16}/>关闭推送</>:<><Bell size={16}/>开启推送</>}</button>
          {!!unread&&<button className="secondary" onClick={()=>void run(async()=>{setMessages(await communityRequest("inbox",{}));await refreshAccount();})}>全部已读</button>}
        </div>
        {messages.map(m=><Link className="message-row" data-unread={!!m.unread} key={m.id} to={m.url}>
          {m.title}<small>{new Date(m.created).toLocaleDateString("zh-CN")}</small></Link>)}
        {!messages.length&&<p>暂无消息</p>}
      </section>
    </>}
  </div>;
}
