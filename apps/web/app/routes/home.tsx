import type { Route } from "./+types/home";
import { catalog, detail } from "../lib/api.server";
import { Showcase } from "../components/catalog";

export async function loader() {
  const items = await catalog();
  return items.length ? await detail(items[0].slug) : null;
}
export const meta = () => [{title: "ianime · 在线番剧"}];
export default function Home({loaderData}: Route.ComponentProps) {
  return loaderData ? <Showcase data={loaderData} home /> : <div className="empty">还没有已发布的番剧</div>;
}
