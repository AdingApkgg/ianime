import { positions } from "./app/lib/url-index.server";
import { redirectPath } from "./app/lib/urls";
import { community } from "./community/index";
import { createRequestHandler, type ServerBuild } from "react-router";
import { online } from "./online";
import { editionLines, editionPath } from "./app/lib/edition.server";
import { stories } from "./app/lib/story.server";

const path = "./build/server/index.js";
const build = await import(path) as ServerBuild;
const render = createRequestHandler(build, "production");
const api = process.env.API_ORIGIN || "http://127.0.0.1:8080";
const files = new Set(new Bun.Glob("**/*").scanSync({ cwd: "./build/client", onlyFiles: true }));

const host=process.env.HOST || "127.0.0.1";
const port=Number(process.env.PORT || 3000);
const origin=process.env.IANIME_ORIGIN||"http://"+host+":"+port;
const state=process.env.IANIME_USERS || (host==="127.0.0.1" ? ":memory:" : "");
const users=state ? community({path:state,origin,api}) : null;
if (users && state!==":memory:") {
  const scan=()=>void users.scan().catch(()=>console.warn("追番更新检查暂时不可用"));
  setTimeout(scan,5000).unref();
  setInterval(scan,120000).unref();
  setInterval(()=>void users.drain().catch(()=>console.warn("推送队列暂时不可用")),15000).unref();
}
const server = Bun.serve({
  idleTimeout: 60,
  maxRequestBodySize: 65536,
  hostname: process.env.HOST || "127.0.0.1",
  port: Number(process.env.PORT || 3000),
  async fetch(request, server) {
    const url=new URL(request.url);
    const { pathname, search } = url;
    if (request.method==="GET" || request.method==="HEAD") {
      const target=redirectPath(url,positions);
      if (target) return new Response(null,{status:308,headers:{Location:target}});
    }
    if (pathname === "/navigation-rules.json") {
      return new Response('{"prefetch":[]}', {headers:{
        "Content-Type":"application/speculationrules+json",
        "Cache-Control":"public, max-age=3600",
      }});
    }
    if (pathname.startsWith("/api/user/")) {
      if (!users) return Response.json({error:"账号服务尚未启用"},{status:503});
      const ip=(process.env.IANIME_CF==="1" && request.headers.get("cf-connecting-ip"))
        || server.requestIP(request)?.address || "unknown";
      return users.run(request,ip);
    }
    if (pathname.startsWith("/online/")) {
      return online(request, api).catch(() => new Response(null, {status:502}));
    }
    if (pathname.startsWith("/media/chapters/")) return stories(request);
    if (pathname.startsWith("/media/editions/")) {
      if (!["GET", "HEAD"].includes(request.method)) return new Response(null, {status:405});
      if (search || !editionPath.test(pathname) || !files.has(pathname.slice(1)))
        return new Response(null, {status:404});
      return new Response(Bun.file("./build/client" + pathname), {headers:{
        "Content-Type":"application/vnd.apple.mpegurl", "Cache-Control":"private, no-store",
      }});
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
      const response = await fetch(api + pathname + search, { method: request.method, headers, redirect: "manual",
        body: write ? await request.text() : undefined })
        .catch(() => new Response(null, { status: 502 }));
      if (pathname === "/api/admin/overview" && request.method==="GET" && response.ok) {
        try {
          const report=await response.json() as {catalog:{slug:string;position?:number}[]};
          for (const row of report.catalog) row.position=positions.get(row.slug);
          return Response.json(report,{headers:{"Cache-Control":"private, no-store"}});
        } catch { return new Response(null, {status:502}); }
      }
      const episode = /^\/api\/v1\/series\/(bgm-18692)\/episodes\/([1-9]\d*)\/lines$/.exec(pathname);
      if (!episode || !response.ok || request.method !== "GET") return response;
      try {
        return Response.json(editionLines(episode[1], episode[2], await response.json()), {
          headers: {"Cache-Control":"private, no-store"},
        });
      } catch { return new Response(null, {status:502}); }
    }
    if (files.has(pathname.slice(1))) {
      return new Response(Bun.file("./build/client" + pathname), {
        headers: { "Cache-Control": pathname.startsWith("/assets/") || pathname.startsWith("/covers/")
          ? "public, max-age=31536000, immutable" : "public, max-age=300" },
      });
    }
    const response = await render(request);
    if (response.headers.get("content-type")?.includes("text/html")) {
      // 动态 SSR 不参与 CDN 推测预取，路由切换仍由 React Router 负责。
      response.headers.set("Speculation-Rules", '"/navigation-rules.json"');
    }
    return response;
  },
});
console.log("ianime Web", server.url.href);
