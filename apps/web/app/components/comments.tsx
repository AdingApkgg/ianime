import {useEffect,useState} from "react";
import {Link} from "react-router";
import {MessageCircle,Reply,Send} from "lucide-react";
import {communityRequest,useAccount} from "../lib/library";

type Entry={id:number;episode:string;href?:string;name:string;body:string;mine:number;updated:number;state:string;quote?:string;replyName?:string};
type Page={items:Entry[];more:boolean};
function usePage(url:string,token?:string) {
  const [data,setData]=useState<Page>({items:[],more:false}),[notice,setNotice]=useState("");
  const [revision,setRevision]=useState(0),[before,setBefore]=useState(0);
  const refresh=()=>{setBefore(0);setRevision(i=>i+1);};
  useEffect(()=>{
    let closed=false;
    if(!before)setData({items:[],more:false});
    void communityRequest<Page>(url+(before?"&before="+before:""),undefined,token).then(page=>{
      if (!closed)setData(prev=>before?{...page,items:[...prev.items,...page.items]}:page);
    }).catch(()=>{if(!closed)setNotice("读取失败，请刷新重试");});
    return ()=>{closed=true;};
  },[before,url,revision,token]);
  return {items:data.items,notice,setNotice,refresh,more:data.more&&<button className="secondary" onClick={()=>setBefore(data.items.at(-1)!.id)}>加载更多</button>};
}
function EntryText({item:c}:{item:Entry}) {
  return <><div className="comment-name"><b>{c.name}</b>
    <time>{new Date(c.updated).toLocaleString("zh-CN")}</time>
    {c.state!=="public"&&<small>{c.state==="pending"?"待审核":"未通过"}</small>}</div>
    {c.quote&&<blockquote>{c.replyName} · {c.quote.slice(0,100)}</blockquote>}
    <p>{c.body}</p></>;
}
export function Comments({episode,back}:{episode:string;back:string}) {
  const {user,ready}=useAccount();
  return <section id="comments" className="identity comments">
    <h2><MessageCircle size={20}/>本集评论</h2>
    {ready&&<Thread back={back} key={episode+user?.id} episode={episode} logged={!!user}/>}
  </section>;
}
function Thread({episode,back,logged}:{episode:string;back:string;logged:boolean}) {
  const {items,notice,setNotice,refresh,more}=usePage("comments?episode="+encodeURIComponent(episode));
  const [target,setTarget]=useState<Entry>(),[editing,setEditing]=useState(false);
  const [body,setBody]=useState(""),[busy,setBusy]=useState(false);
  function choose(item?:Entry,edit=false) {
    setTarget(item);setEditing(edit);setBody(edit&&item?item.body:"");
    if(item) document.getElementById("comment-field")?.focus();
  }
  async function submit(remove?:Entry) {
    if(busy)return;
    setBusy(true);
    try {
      await communityRequest("comments",remove?{id:remove.id,episode,remove:true}:
        {episode,id:editing?target?.id:undefined,body,parent:editing?undefined:target?.id});
      choose();setNotice(remove?"已删除":"已提交，审核通过后公开。");refresh();
    } catch(e){setNotice(e instanceof Error?e.message:"提交失败");}
    finally{setBusy(false);}
  }
  return <>
    {logged?<form onSubmit={e=>{e.preventDefault();void submit();}}>
      {target&&<div>{editing?"编辑评论":"回复 "+target.name} <button type="button" onClick={()=>choose()}>取消</button></div>}
      <textarea id="comment-field" aria-label="本集评论" value={body} onChange={e=>setBody(e.target.value)}
        placeholder="聊聊这集吧，注意避免剧透。审核通过后公开。" maxLength={500} required/>
      <div className="between"><small>{body.length} / 500</small><button className="primary" disabled={busy||!body.trim()}>
        <Send size={16}/>{editing?"保存修改":target?"提交回复":"发表评论"}</button></div>
    </form>:<p><Link to={"/account?back="+encodeURIComponent(back)}>登录后参与讨论</Link></p>}
    <div role="status">{notice}</div>
    {items.map(c=><article key={c.id}><EntryText item={c}/>
      <div className="account-tools">{logged&&c.state==="public"&&<button onClick={()=>choose(c)}><Reply size={14}/>回复</button>}
        {!!c.mine&&<><button onClick={()=>choose(c,true)}>编辑</button>
          <button disabled={busy} onClick={()=>{if(confirm("确认删除这条评论？"))void submit(c);}}>删除</button></>}</div>
    </article>)}
    {!items.length && !notice && <p>还没有评论，来聊聊你的看法吧。</p>}
    {more}<button className="sort" onClick={()=>{setNotice("");refresh();}}>刷新评论</button>
  </>;
}
export function Moderation({token}:{token:string}) {
  const [state,setState]=useState("pending");
  return <details className="identity comments"><summary>评论审核</summary>
    <div className="account-tabs">{[["pending","待审核"],["public","已公开"],["rejected","未通过"]].map(([key,label])=>
      <button key={key} aria-pressed={state===key} onClick={()=>setState(key)}>{label}</button>)}</div>
    <Review key={state} token={token} state={state}/>
  </details>;
}
function Review({token,state}:{token:string;state:string}) {
  const {items,notice,setNotice,refresh,more}=usePage("moderation?state="+state,token);
  async function review(c:Entry,next:string) {
    try {await communityRequest("moderation",{id:c.id,state:next,updated:c.updated},token);setNotice("已处理");refresh();}
    catch(e){setNotice(e instanceof Error?e.message:"操作失败");}
  }
  return <>
    <button className="sort" onClick={refresh}>刷新评论</button><div role="status">{notice}</div>
    {items.map(c=><article key={c.id}>
      {c.href ? <Link to={c.href}>{c.href.split("#")[0]}</Link> : <a href={c.episode+"#comments"}>查看分集</a>}<EntryText item={c}/>
      <div className="account-tools">
        {state!=="public"&&<button className="secondary" onClick={()=>void review(c,"public")}>审核通过</button>}
        {state!=="rejected"&&<button className="secondary" onClick={()=>void review(c,"rejected")}>{state==="public"?"下架":"拒绝"}</button>}
      </div></article>)}
    {!items.length&&<p>没有匹配的评论</p>}{more}
  </>;
}
