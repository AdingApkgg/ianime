import type { Route } from "./+types/weekly";
import { FullWeek } from "../components/weekly";
import { collection, weeklyEntries } from "../lib/popular.server";

export async function loader() {
  const rows=await collection();
  const items = weeklyEntries(rows);
  const unknown=rows.filter(r=>r.status==="airing" && r.slot==null).length;
  return {items, unknown, offline:rows[0]?.offline, now:Math.floor(Date.now()/1000)};
}

export const meta = () => [{title:"本周放送表 · iAnime"}];

export default function Weekly({loaderData}:Route.ComponentProps) {
  return <FullWeek {...loaderData}/>;
}
