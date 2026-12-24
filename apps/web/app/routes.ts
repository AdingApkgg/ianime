import { index, route, type RouteConfig } from "@react-router/dev/routes";

export default [
  index("routes/home.tsx"),
  route("library", "routes/library.tsx"),
  route("account","routes/account.tsx"),
  route("genres", "routes/genres.tsx"),
  route("rankings", "routes/rankings.tsx"),
  route("cast/:name?", "routes/cast.tsx"),
  route("suggest", "routes/suggest.ts"),
  route("weekly", "routes/weekly.tsx"),
  route("dash/anime", "routes/admin.tsx"),
  route("anime/:slug", "routes/detail.tsx"),
  route("anime/:slug/:key", "routes/watch.tsx"),
] satisfies RouteConfig;
