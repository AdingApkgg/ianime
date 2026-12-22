import type { Route } from "./+types/library";
import { Link, useSearchParams } from "react-router";
import { catalog } from "../lib/api.server";
import { useLibrary, watchPath, clock } from "../lib/library";
import { airing, updateLabel } from "../components/catalog";

export const loader = () => catalog();
export const meta = () => [{title: "番剧库 · ianime"}];
export default function Library({ loaderData }: Route.ComponentProps) {
  const [params] = useSearchParams();
  const tab = params.get("tab");
  const q = params.get("q")?.trim() ?? "";
  const { follows, history } = useLibrary();
  const items = loaderData.filter(s => {
    if (tab === "following") return follows.includes(s.slug);
    if (tab === "history") return !!history[s.slug];
    return [s.title, s.synopsis, ...s.tags].some(t => t.toLowerCase().includes(q.toLowerCase()));
  });
  if (tab === "history") items.sort((a,b) => history[b.slug].updated - history[a.slug].updated);
  return <section className="wrap library">
    <h1>{tab === "following" ? "我的追番" : tab === "history" ? "观看历史" : q ? "搜索结果 · " + q : "番剧库"}</h1>
    <div className="gallery">{items.map(s => {
      const last = tab === "history" && history[s.slug];
      return <Link key={s.slug} to={last ? watchPath(s.slug, last.key) : "/anime/" + s.slug}>
        <img src={s.artwork} alt="" /><h3>{s.title}</h3>
        <p>{last ? (last.ended ? "已看完本集" : "上次看到 " + clock(last.time)) : updateLabel(s)}</p>
        {!last && <p>{airing(s) || s.tags.join(" · ")}</p>}
      </Link>;
    })}</div>
    {!items.length && <div className="empty">{q ? "没有找到相关番剧" : "这里暂时为空"}
      <Link className="secondary" to="/">回首页看看</Link></div>}
  </section>;
}
