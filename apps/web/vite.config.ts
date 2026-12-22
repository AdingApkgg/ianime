import { reactRouter } from "@react-router/dev/vite";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";
import { once } from "node:events";
import { online } from "./online.ts";

const api = process.env.API_ORIGIN || "http://127.0.0.1:8080";

export default defineConfig({
  plugins: [tailwindcss(), reactRouter(), {
    name: "online-media",
    configureServer(server) {
      server.middlewares.use(async (req, res, next) => {
        if (!req.url?.startsWith("/online/")) return next();
        const controller = new AbortController();
        res.once("close", () => controller.abort());
        const headers = new Headers();
        for (const key of ["range", "sec-fetch-site"]) {
          const value = req.headers[key];
          if (typeof value === "string") headers.set(key, value);
        }
        try {
          const response = await online(new Request("http://localhost" + req.url, {
            method: req.method, signal: controller.signal, headers,
          }), api);
          res.writeHead(response.status, Object.fromEntries(response.headers));
          if (response.body) {
            const reader = response.body.getReader();
            while (!controller.signal.aborted) {
              const {value,done} = await reader.read();
              if (done) break;
              if (!res.write(value)) await once(res, "drain", {signal:controller.signal});
            }
          }
          res.end();
        } catch {
          if (res.headersSent) res.destroy();
          else res.writeHead(502).end();
        }
      });
    },
  }],
  server: { proxy: { "/api/": api, "/media/": api } },
});
