import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { ListVideo, LoaderCircle } from "lucide-react";
import { watchPath } from "../lib/library";

// 每次只等待最近一次点击。离开页面取消轮询，已提交给后台的同集任务继续复用。
export function OnDemand({ slug, keys }: { slug: string; keys: string[] }) {
  const navigate = useNavigate();
  const active = useRef<AbortController | null>(null);
  const [waiting, setWaiting] = useState("");
  const [message, setMessage] = useState("");
  const [expanded, setExpanded] = useState(false);
  useEffect(() => () => active.current?.abort(), []);

  async function request(key: string) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setWaiting(key);
    setMessage("");
    const endpoint = "/api/v1/series/" + encodeURIComponent(slug) + "/episodes/" + encodeURIComponent(key);
    const opts = { signal:controller.signal, cache:"no-store" } as const;
    const timeout = window.setTimeout(() => controller.abort("timeout"), 55000);
    try {
      const response = await fetch(endpoint + "/resolve", { ...opts, method:"POST" });
      if (response.status === 429) {
        setMessage("第 " + key + " 集正在等待线路恢复或队列已满，请稍后再试。");
        return;
      }
      if (response.status === 404) {
        setMessage("第 " + key + " 集暂时无法解析，请刷新查看最新集数。");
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
        await navigate(watchPath(slug,key));
      }
    } catch {
      if (!controller.signal.aborted) setMessage("第 " + key + " 集解析服务暂时不可用，请稍后重试。");
    } finally {
      window.clearTimeout(timeout);
      if (controller.signal.reason === "timeout") setMessage("第 " + key + " 集解析时间较长，可以稍后重试。");
      active.current = null;
      setWaiting("");
    }
  }

  if (keys.length === 0) return null;
  const page = 24;
  return <section className="on-demand">
    <div className="section-title"><ListVideo size={22}/><h2>按需解析</h2><small>{keys.length} 集待验播</small></div>
    <p role="status">{waiting ? <>正在验播第 {waiting} 集，通过后自动播放…
      <button className="underline" type="button" onClick={() => active.current?.abort()}>停止等待</button></> :
      message || "选择集数后检查线路，验播通过后自动播放。"}</p>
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
