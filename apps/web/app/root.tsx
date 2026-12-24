import { Bookmark, CalendarDays, History, Library, Search, House, CodeXml, X } from "lucide-react";
import { Dialog } from "@base-ui/react/dialog";
import { useState } from "react";
import { Link, Links, Meta, Outlet, Scripts, ScrollRestoration, isRouteErrorResponse, useLocation, useNavigate } from "react-router";
import type { Route } from "./+types/root";
import "./style.css";

export function Layout({ children }: { children: React.ReactNode }) {
  return <html lang="zh-CN"><head>
    <meta charSet="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <meta name="theme-color" content="#0c0d12" />
    <link rel="icon" href="/mark.svg" /><Meta /><Links />
  </head><body>{children}<ScrollRestoration /><Scripts /></body></html>;
}

function SearchBox() {
  const [open, setOpen] = useState(false);
  const navigate = useNavigate();
  const {pathname, search} = useLocation();
  const filters = new URLSearchParams(search);
  const scoped = pathname === "/library" && !filters.has("tab");
  return <Dialog.Root open={open} onOpenChange={setOpen}>
    <Dialog.Trigger aria-label="搜索" className="tool open-search"><Search size={18} /><span>搜索番剧</span></Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Backdrop className="backdrop" />
      <Dialog.Popup className="search-dialog">
        <div className="flex items-center justify-between">
          <Dialog.Title className="text-xl font-bold">搜索番剧</Dialog.Title>
          <Dialog.Close aria-label="关闭" className="tool"><X size={20} /></Dialog.Close>
        </div>
        <form className="flex gap-2 mt-5" onSubmit={event => {
          event.preventDefault();
          const q = String(new FormData(event.currentTarget).get("q") || "").trim();
          setOpen(false);
          const params = scoped ? new URLSearchParams(filters) : new URLSearchParams();
          params.delete("page");
          if (q) params.set("q",q);
          else params.delete("q");
          navigate("/library?" + params);
        }}>
          <input name="q" autoFocus defaultValue={scoped ? filters.get("q") ?? "" : ""}
            placeholder="番名、日文名、标签或简介" aria-label="番名或标签" maxLength={60} />
          <button className="primary">搜索</button>
        </form>
      </Dialog.Popup>
    </Dialog.Portal>
  </Dialog.Root>;
}

function Header() {
  const { pathname, search } = useLocation();
  const tab = new URLSearchParams(search).get("tab");
  const active = pathname === "/" || pathname === "/weekly" ? pathname :
    pathname === "/library" && tab ? "/library?tab=" + tab : "/library";
  return <header className="top"><div className="wrap flex items-center">
    <Link className="brand" to="/"><img alt="" width="36" height="36" src="/mark.svg"/>iAnime</Link>
    <nav aria-label="主导航">{([
      ["/", "首页", House], ["/library", "番剧库", Library],
      ["/weekly", "放送表", CalendarDays],
      ["/library?tab=following", "我的追番", Bookmark],
      ["/library?tab=history", "观看历史", History],
    ] as const).map(([url, title, Icon]) =>
      <Link to={url} key={url} aria-current={active === url ? "page" : undefined}>
        <Icon size={18} />{title}
      </Link>)}</nav>
    <div className="ml-auto flex items-center gap-3">
      <SearchBox />
      <a href="https://github.com/AdingApkgg/ianime" className="tool" aria-label="GitHub 源码"><CodeXml size={21}/></a>
    </div>
  </div></header>;
}

export default function App() {
  return <><Header /><main><Outlet /></main>
    <footer className="wrap">iAnime <span>·</span> <a href="https://github.com/AdingApkgg/ianime">开源项目</a> <span>·</span> AGPL-3.0</footer></>;
}

export function ErrorBoundary({ error }: Route.ErrorBoundaryProps) {
  const missing = isRouteErrorResponse(error) && error.status === 404;
  return <main className="empty"><h1>{missing ? "找不到这部番剧或剧集" : "暂时无法加载内容"}</h1>
    <a className="primary" href="/">回到首页</a></main>;
}
