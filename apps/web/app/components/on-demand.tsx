import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router";
import { ListVideo, LoaderCircle } from "lucide-react";
import {playPath} from "../lib/urls";

// 快捷按钮和选集列表共用一次轮询。离开页面取消等待，已提交的同集任务继续复用。
function useDemand(slug: string, position?:number) {
  const navigate = useNavigate();
  const active = useRef<AbortController | null>(null);
  const [waiting, setWaiting] = useState("");
  const [error, setError] = useState<{key:string; message:string}>();
  useEffect(() => () => active.current?.abort(), []);

  async function request(key: string) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setWaiting(key);
    setError(undefined);
    const fail = (reason:string) => setError({key, message:"第 " + key + " 集" + reason});
    const endpoint = "/api/v1/series/" + encodeURIComponent(slug) + "/episodes/" + encodeURIComponent(key);
    const opts = { signal:controller.signal, cache:"no-store" } as const;
    const timeout = window.setTimeout(() => controller.abort("timeout"), 55000);
    try {
      const response = await fetch(endpoint + "/resolve", { ...opts, method:"POST" });
      if (response.status === 429) {
        fail("正在等待线路恢复或队列已满，请稍后再试。");
        return;
      }
      if (response.status === 404) {
        fail("暂时无法解析，请刷新查看最新集数。");
        return;
      }
      if (response.status !== 204 && response.status !== 202) throw new Error();
      if (response.status === 202) {
        while (!controller.signal.aborted) {
          await new Promise<void>(resolve => {
            const timer = window.setTimeout(() => {
              controller.signal.removeEventListener("abort", stop);
              resolve();
            }, 2000);
            function stop() {
              window.clearTimeout(timer);
              resolve();
            }
            controller.signal.addEventListener("abort", stop, { once:true });
          });
          if (controller.signal.aborted) return;
          const check = await fetch(endpoint + "/lines", opts);
          if (check.status === 200) {
            await check.body?.cancel();
            break;
          }
          if (check.status !== 404) throw new Error();
        }
      }
      if (!controller.signal.aborted) {
        window.clearTimeout(timeout);
        await navigate(playPath({slug,position},key));
      }
    } catch {
      if (!controller.signal.aborted) fail("解析服务暂时不可用，请稍后重试。");
    } finally {
      window.clearTimeout(timeout);
      if (controller.signal.reason === "timeout") fail("解析时间较长，可以稍后重试。");
      active.current = null;
      setWaiting("");
    }
  }
  return {waiting,error,request,stop:()=>active.current?.abort()};
}

const Demand = createContext<ReturnType<typeof useDemand> | null>(null);

export function DemandScope({slug,position,children}:{slug:string; position?:number; children:ReactNode}) {
  const state = useDemand(slug,position);
  return <Demand.Provider value={state}>{children}</Demand.Provider>;
}

export function ResolveButton({episode,compact=false}:{episode:string; compact?:boolean}) {
  const state = useContext(Demand);
  if (!state) throw new Error("解析按钮需要 DemandScope");
  const {waiting,error,request,stop} = state;
  const busy = waiting===episode;
  return <div className={compact ? "min-w-0 text-right" : "min-w-0"}>
    <button type="button" className={compact ? "inline-flex min-h-9 items-center gap-1 text-pink-300" : "primary"}
      disabled={!!waiting && !busy} onClick={busy ? stop : ()=>request(episode)}>
      {busy ? <><LoaderCircle className="motion-safe:animate-spin" size={15}/>停止等待</> :
        <>{!compact && <ListVideo size={17}/>}解析第 {episode} 集</>}
    </button>
    {error?.key===episode && <small className="block max-w-64" role="status">{error.message}</small>}
  </div>;
}

export function OnDemand({ slug, keys }: { slug: string; keys: string[] }) {
  const state = useContext(Demand);
  const [expanded, setExpanded] = useState(false);
  if (keys.length === 0) return null;
  if (!state) return <DemandScope slug={slug}><OnDemand slug={slug} keys={keys}/></DemandScope>;
  const {waiting,error,request,stop} = state;
  const page = 24;
  return <section className="on-demand">
    <div className="section-title"><ListVideo size={22}/><h2>按需解析</h2><small>{keys.length} 集待验播</small></div>
    <p role="status">{waiting ? <>正在验播第 {waiting} 集，通过后自动播放…
      <button className="underline" type="button" onClick={stop}>停止等待</button></> :
      error?.message || "选择集数后检查线路，验播通过后自动播放。"}</p>
    <div className="request-grid" aria-busy={!!waiting}>
      {(expanded ? keys : keys.slice(0,page)).map(key => <button key={key}
        type="button" onClick={()=>request(key)} disabled={!!waiting}>
        {waiting===key && <LoaderCircle className="motion-safe:animate-spin" size={14}/>}第 {key} 集
      </button>)}
    </div>
    {keys.length>page && <button type="button" className="more" aria-expanded={expanded} disabled={!!waiting}
      onClick={()=>setExpanded(!expanded)}>{expanded ? "收起" : "显示全部待验播集数"}</button>}
  </section>;
}
