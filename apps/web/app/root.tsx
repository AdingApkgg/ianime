import {useEffect} from "react";
import {bootstrap,refreshAccount,useAccount} from "./lib/library";
import { Header, Footer } from "./components/site-nav";
import { Links, Meta, Outlet, Scripts, ScrollRestoration, isRouteErrorResponse, useMatches } from "react-router";
import type { Route } from "./+types/root";
import "./style.css";
import "./discovery.css";
import "./community.css";

export function Layout({ children }: { children: React.ReactNode }) {
  return <html lang="zh-CN"><head>
    <meta charSet="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <meta name="theme-color" content="#0c0d12" />
    <link rel="manifest" href="/manifest.webmanifest"/><link rel="icon" href="/mark.svg" /><Meta /><Links />
  </head><body>{children}<ScrollRestoration /><Scripts /></body></html>;
}

export default function App() {
  useEffect(bootstrap,[]);
  const account=useAccount();
  const data=useMatches().at(-1)?.loaderData;
  const offline=data && typeof data==="object" && "offline" in data && data.offline===true;
  return <><Header /><main>
    {!account.ready && account.status && <div className="wrap read-notice" role="status">
      账号状态读取失败，已暂停加载播放进度。
      <button className="secondary" onClick={()=>void refreshAccount()}>重新连接</button>
    </div>}
    {offline===true && <div className="wrap read-notice" role="status">
      暂时无法获取播放线路，仍可浏览已收录的番剧。
      <button className="secondary" onClick={()=>location.reload()}>重新加载</button>
    </div>}
    <Outlet />
  </main><Footer /></>;
}

export function ErrorBoundary({ error }: Route.ErrorBoundaryProps) {
  const missing = isRouteErrorResponse(error) && error.status === 404;
  return <main className="empty"><h1>{missing ? "找不到这部番剧或剧集" : "暂时无法加载内容"}</h1>
    {!missing && <button className="secondary" onClick={()=>location.reload()}>重新加载</button>}
    <a className="primary" href="/">回到首页</a></main>;
}
