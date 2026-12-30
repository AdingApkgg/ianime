// 数字是只追加的站内目录号。Bangumi ID、榜单名次和个人记录的键均不能充当短号。
export type TitleRef = {slug:string; position?:number};
export const episodeNumber = /^[1-9]\d{0,5}$/;
const shortNumber = /^[1-9]\d{0,9}$/;
const legacySlug = /^[a-z0-9][a-z0-9-]{0,99}$/;
const personal = ["following","favorites","history","likes"];

export function seriesPath(row:TitleRef) {
  return "/"+(row.position || encodeURIComponent(row.slug));
}
export function playPath(row:TitleRef, key:string) {
  return seriesPath(row)+"/"+encodeURIComponent(key);
}

// 没有正式目录的开发数据仍使用 slug，未知数字不能回退到同名 slug 或外部编号。
export function lookupSlug(segment:string, entries:readonly TitleRef[]) {
  if (shortNumber.test(segment)) {
    const row = entries[Number(segment)-1];
    return row?.position === Number(segment) ? row.slug : undefined;
  }
  return legacySlug.test(segment) && !/^\d+(?:e\d+)?$/i.test(segment) ? segment : undefined;
}

export function personalTab(path:string) {
  return personal.find(name=>path==="/"+name);
}
export function libraryPath(input:URLSearchParams) {
  const query=new URLSearchParams(input);
  const tab=query.get("tab");
  const path=tab && personal.includes(tab) ? "/"+tab : "";
  if (path) query.delete("tab");
  return (path || (query.size ? "/" : "/library"))+(query.size ? "?"+query : "");
}
export function hasCatalogFilters(query:URLSearchParams) {
  return ["q","tag","year","season","sort","page","format","platform","status","play","board","tab"]
    .some(key=>query.has(key));
}

const aliases=new Map([
  ["/anime","/"],["/anime/genres","/genres"],["/anime/cast","/cast"],
  ["/anime/rankings","/rankings"],["/anime/schedule","/schedule"],["/weekly","/schedule"],
  ["/anime/favorites","/favorites"],["/anime/history","/history"],["/anime/library","/library"],
]);

// 只改前台路径。旧的评论、进度、收藏和下载地址仍用原始键。
export function publicPath(path:string, positions:ReadonlyMap<string,number>) {
  const hit=/^\/(?:anime\/)?(?:series\/)?([a-z0-9-]+)(?:\/([1-9]\d{0,5}))?(#comments)?$/.exec(path);
  if (!hit || !legacySlug.test(hit[1])) return;
  const [,slug,key,hash]=hit;
  const position=positions.get(slug);
  if (!position && (!path.startsWith("/anime/") || /^\d+$/.test(slug))) return;
  const ref={slug,position};
  return (key ? playPath(ref,key) : seriesPath(ref))+(hash || "");
}

export function redirectPath(url:URL, positions:ReadonlyMap<string,number>) {
  const {pathname,search,searchParams}=url;
  const path=pathname.replace(/\/$/, "");
  if (path==="/library" || path==="/anime/library" || (path==="/anime" || path==="") && personal.includes(searchParams.get("tab") ?? "")) {
    const next=libraryPath(searchParams);
    return next===pathname+search ? undefined : next;
  }
  const target=aliases.get(path);
  if (target) return target+search;
  if (/^\/anime\/cast\/[^/]+$/.test(path)) return path.slice(6)+search;
  const next=publicPath(path,positions);
  if (next && next!==pathname) return next+search;
  if (/^\/anime\/(?:series\/)?[1-9]\d{0,9}(?:\/[1-9]\d{0,5})?$/.test(path))
    return path.replace(/^\/anime\/(?:series\/)?/,"/")+search;
}
