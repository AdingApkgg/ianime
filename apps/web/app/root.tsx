import { Header, Footer } from "./components/site-nav";
import { Links, Meta, Outlet, Scripts, ScrollRestoration, isRouteErrorResponse } from "react-router";
import type { Route } from "./+types/root";
import "./style.css";
import "./discovery.css";

export function Layout({ children }: { children: React.ReactNode }) {
  return <html lang="zh-CN"><head>
    <meta charSet="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <meta name="theme-color" content="#0c0d12" />
    <link rel="icon" href="/mark.svg" /><Meta /><Links />
  </head><body>{children}<ScrollRestoration /><Scripts /></body></html>;
}

export default function App() {
  return <><Header /><main><Outlet /></main><Footer /></>;
}

export function ErrorBoundary({ error }: Route.ErrorBoundaryProps) {
  const missing = isRouteErrorResponse(error) && error.status === 404;
  return <main className="empty"><h1>{missing ? "找不到这部番剧或剧集" : "暂时无法加载内容"}</h1>
    {!missing && <button className="secondary" onClick={()=>location.reload()}>重新加载</button>}
    <a className="primary" href="/">回到首页</a></main>;
}
