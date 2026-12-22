import type { Route } from "./+types/detail";
import { detail } from "../lib/api.server";
import { Showcase } from "../components/catalog";

export function loader({params}: Route.LoaderArgs) {
  return detail(params.slug);
}
export const meta = ({loaderData}: Route.MetaArgs) => [
  {title: (loaderData?.series.title ?? "番剧详情") + " · ianime"},
  {name: "description", content: loaderData?.series.synopsis},
];
export default function Anime({loaderData}: Route.ComponentProps) {
  return <Showcase data={loaderData} />;
}
