import type { Route } from "./+types/library";
import {LibraryView} from "../components/library-view";
import {libraryData} from "../lib/browse.server";

export async function loader({request}:Route.LoaderArgs) {
  return libraryData(request);
}
export const meta = () => [{title:"番剧库 · iAnime"}];
export default function Library({loaderData}:Route.ComponentProps) {
  return <LibraryView data={loaderData}/>;
}
