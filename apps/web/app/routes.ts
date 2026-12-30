import { index, route, type RouteConfig } from "@react-router/dev/routes";

export default [
  index("routes/home.tsx"),
  route("library", "routes/library.tsx"),
  ...["following","history","favorites","likes"].map(path=>route(path,"routes/library.tsx",{id:"personal-"+path})),
  route("account","routes/account.tsx"),
  route("genres", "routes/genres.tsx"),
  route("rankings", "routes/rankings.tsx"),
  route("cast/:name?", "routes/cast.tsx"),
  route("suggest", "routes/suggest.ts"),
  route("schedule", "routes/weekly.tsx"),
  route("dash/anime", "routes/admin.tsx"),
  route(":slug", "routes/detail.tsx"),
  route(":slug/:key", "routes/watch.tsx"),
] satisfies RouteConfig;
