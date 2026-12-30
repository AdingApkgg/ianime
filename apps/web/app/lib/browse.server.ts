import { availableBoards, card, collection, currentSeason, ranked } from "./popular.server";
import { filterLibrary, libraryOptions, paginate } from "./library-filters";
import { personalTab } from "./urls";

export async function libraryData(request:Request) {
  const {pathname,searchParams:params}=new URL(request.url);
  const tab=personalTab(pathname);
  const rows=await collection();
  const board=tab ? undefined : availableBoards.find(b=>b.key===params.get("board"));
  const season=currentSeason();
  // 私人页只需要筛选后的顺序。浏览器取本机收藏与历史的交集，再按需取卡片。
  const matches=tab && [...params.keys()].every(k=>k==="page") ? null :
    filterLibrary(ranked(rows,board),params,season);
  const page=paginate(tab ? [] : matches ?? [],Number(params.get("page")),36);
  return {...page,offline:rows[0]?.offline,items:page.items.map(card),options:libraryOptions(rows),
    play:params.get("play")==="1",tab,order:tab ? matches?.map(row=>row.slug) : undefined,
    boards:availableBoards,board,season};
}
