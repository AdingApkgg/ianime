import { index, route, type RouteConfig } from "@react-router/dev/routes";

export default [
  index("routes/home.tsx"),
  route("library", "routes/library.tsx"),
  route("weekly", "routes/weekly.tsx"),
  route("dash/anime", "routes/admin.tsx"),
  route("anime/:slug", "routes/detail.tsx"),
  route("anime/:slug/:key", "routes/watch.tsx"),
] satisfies RouteConfig;
