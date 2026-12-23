import { createRequestHandler, type ServerBuild } from "react-router";
import { online } from "./online";

const path = "./build/server/index.js";
const build = await import(path) as ServerBuild;
const render = createRequestHandler(build, "production");
const api = process.env.API_ORIGIN || "http://127.0.0.1:8080";
const files = new Set(new Bun.Glob("**/*").scanSync({ cwd: "./build/client", onlyFiles: true }));

const server = Bun.serve({
  idleTimeout: 60,
  maxRequestBodySize: 8192,
  hostname: process.env.HOST || "127.0.0.1",
  port: Number(process.env.PORT || 3000),
  async fetch(request) {
    const { pathname, search } = new URL(request.url);
    if (pathname.startsWith("/online/")) {
      return online(request, api).catch(() => new Response(null, {status:502}));
    }
    if (pathname.startsWith("/media/") || pathname.startsWith("/api/")) {
      const admin = pathname === "/api/admin/control" || pathname === "/api/admin/overview" ||
        pathname === "/api/admin/stats";
      const write = pathname === "/api/admin/control" && request.method === "POST";
      const demand = request.method === "POST" &&
        /^\/api\/v1\/series\/[a-z0-9-]+\/episodes\/[1-9]\d*\/resolve$/.test(pathname);
      if (demand) {
        const site = request.headers.get("sec-fetch-site");
        const origin = request.headers.get("origin");
        const host = request.headers.get("host");
        if ((site && site !== "same-origin") ||
            (origin && origin !== "https://" + host && origin !== "http://" + host))
          return new Response(null, { status: 403 });
        if (search || await request.text()) return new Response(null, { status: 400 });
      }
      if (!write && !demand && !["GET", "HEAD"].includes(request.method)) return new Response(null, { status: 405 });
      const headers = new Headers();
      if (admin) headers.set("authorization", request.headers.get("authorization") ?? "");
      if (write) headers.set("content-type","application/json");
      const range = request.headers.get("range");
      if (range) headers.set("range", range);
      return fetch(api + pathname + search, { method: request.method, headers, redirect: "manual",
        body: write ? await request.text() : undefined })
        .catch(() => new Response(null, { status: 502 }));
    }
    if (files.has(pathname.slice(1))) {
      return new Response(Bun.file("./build/client" + pathname), {
        headers: { "Cache-Control": pathname.startsWith("/assets/")
          ? "public, max-age=31536000, immutable" : "public, max-age=300" },
      });
    }
    return render(request);
  },
});
console.log("ianime Web", server.url.href);
