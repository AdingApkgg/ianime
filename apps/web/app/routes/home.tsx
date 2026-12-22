import type { Route } from "./+types/home";
import { catalog, detail } from "../lib/api.server";
import { Showcase, updateLabel } from "../components/catalog";
import { Link } from "react-router";
import { CalendarDays, ChevronRight } from "lucide-react";

export async function loader() {
  const items = await catalog();
  if (!items.length) return null;
  const today = new Date(Date.now() + 9*3600_000);
  const tag = today.getUTCFullYear()+"年"+"冬春夏秋"[Math.floor(today.getUTCMonth()/3)]+"季";
  const season = items.filter(s=>s.season_name===tag);
  const feature = items.find(s=>s.slug==="frieren") ?? items[0];
  return { feature: await detail(feature.slug), season:season.slice(0,8), tag };
}
export const meta = () => [{title: "ianime · 在线番剧"}];
export default function Home({loaderData}: Route.ComponentProps) {
  if (!loaderData) return <div className="empty">还没有已发布的番剧</div>;
  const {feature,season,tag} = loaderData;
  return <Showcase data={feature} home>
    {season.length>0 && <section className="wrap seasonal">
      <div className="section-title"><CalendarDays size={23}/><h2>{tag}新番</h2>
        <Link className="sort ml-auto" to={"/library?q="+encodeURIComponent(tag)}>全部新番 <ChevronRight size={16}/></Link>
      </div>
      <div className="gallery">{season.map(s=><Link key={s.slug} to={"/anime/"+s.slug}>
        <img src={s.artwork} alt="" loading="lazy"/><h3>{s.title}</h3><p>{updateLabel(s)}</p>
      </Link>)}</div>
    </section>}
  </Showcase>;
}
