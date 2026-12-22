// 仅由浏览器验收脚本 preload。继续读取真实服务器，收到标志后切断正在读取的主镜像。
import { existsSync, readFileSync, writeFileSync } from "node:fs";
const original = globalThis.fetch;
const cut = process.env.CUT_FILE!;
globalThis.fetch = (async (url: string | URL | Request, options?: RequestInit) => {
  const parsed = new URL(url instanceof Request ? url.url : url);
  if (!parsed.hostname.endsWith(".archive.org")) return original(url, options);
  const range = new Headers(options?.headers).get("range");
  console.log("request", parsed.hostname, range);
  const response = await original(url, options);
  console.log("upstream", parsed.hostname, response.status, response.headers.get("content-range"));
  if (!response.body || !response.ok) return response;
  const source = response.body.getReader();
  let offset = Number(range?.match(/^bytes=(\d+)/)?.[1]);
  return new Response(new ReadableStream({
    async pull(controller) {
      const chunk = await source.read();
      if (existsSync(cut) && readFileSync(cut,"utf8") === parsed.hostname) {
        console.log("cut", parsed.hostname, range, offset);
        if (!existsSync(cut+".hit")) writeFileSync(cut+".hit",JSON.stringify({host:parsed.hostname, offset}));
        controller.error(new Error("test disconnect"));
        void source.cancel().catch(() => {});
      } else if (chunk.done) controller.close();
      else {
        offset += chunk.value.byteLength;
        controller.enqueue(chunk.value);
      }
    },
    cancel() {return source.cancel().catch(() => {});},
  }), {status: response.status, headers: response.headers});
}) as typeof fetch;
