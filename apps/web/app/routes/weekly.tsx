import type { Route } from "./+types/weekly";
import { FullWeek } from "../components/weekly";
import { collection, weeklyEntries } from "../lib/popular.server";

export async function loader() {
  const items = weeklyEntries(await collection());
  return {items, now:Math.floor(Date.now()/1000)};
}

export const meta = () => [{title:"本周放送表 · iAnime"}];

export default function Weekly({loaderData}:Route.ComponentProps) {
  return <FullWeek {...loaderData}/>;
}
