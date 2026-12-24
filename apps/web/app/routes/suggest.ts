import { collection, card, suggestions } from "../lib/popular.server";
import type { Route } from "./+types/suggest";

export async function loader({request}:Route.LoaderArgs) {
  const q=new URL(request.url).searchParams;
  if (q.has("ids")) {
    const slugs=new Set(q.get("ids")!.split(",").slice(0,48));
    const rows=(await collection()).filter(r=>slugs.has(r.slug)).map(card);
    return Response.json(rows,{headers:{"Cache-Control":"private, no-store"}});
  }
  return Response.json(suggestions(q.get("q") ?? ""),{headers:{"Cache-Control":"private,max-age=120"}});
}
