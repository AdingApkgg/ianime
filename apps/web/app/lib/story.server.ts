import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import editions from "../../../../tools/import/story_editions.json";

type Edition = (typeof editions)[number];
type Segment = { url: string; ms: number; discontinuity: boolean };
const sha = (value: string) => createHash("sha256").update(value).digest("hex");
const cap = 400_000;

function ensure(ok: unknown): asserts ok {
  if (!ok) throw Error("合辑清单与复核记录不符");
}

function address(raw: string, base: string, host: string) {
  ensure(raw.length <= 2048 && !/[\s\\#]/.test(raw));
  const url = new URL(raw, base);
  ensure(url.origin === "https://" + host && !url.username && !url.password);
  return url;
}

// 只支持已核实的明文 TS 点播。签名参数仅在本次请求中传递，不进入磁盘、日志或摘要。
export function splitStories(spec: Edition, base: string, text: string) {
  ensure(text.length <= cap);
  const rows = text.trim().split(/\r?\n/).filter(Boolean);
  ensure(rows[0] === "#EXTM3U" && rows.at(-1) === "#EXT-X-ENDLIST");
  const parts: Segment[] = [], paths: string[] = [], marks: number[] = [];
  let discontinuity = false;
  for (let i=1; i<rows.length-1; ++i) {
    const line = rows[i];
    if (parts.length === 0 && /^#EXT-X-(?:VERSION:\d+|MEDIA-SEQUENCE:0|TARGETDURATION:\d+|PLAYLIST-TYPE:VOD)$/.test(line)) continue;
    if (line === "#EXT-X-DISCONTINUITY") {
      ensure(!discontinuity);
      discontinuity = true;
      marks.push(parts.length);
      continue;
    }
    const time = /^#EXTINF:(\d{1,2}(?:\.\d{1,6})?),$/.exec(line);
    ensure(time && i+1 < rows.length-1);
    const url = address(rows[++i], base, spec.host);
    ensure(url.pathname.endsWith(".ts"));
    const ms = Math.round(Number(time[1])*1000);
    ensure(ms > 0);
    parts.push({url: url.href, ms, discontinuity});
    paths.push(url.origin + url.pathname);
    discontinuity = false;
  }
  ensure(!discontinuity && parts.length === spec.count && spec.split > 0 && spec.split < parts.length &&
    sha(paths.join("\n")) === spec.paths && sha(JSON.stringify([parts.map(p=>p.ms), marks])) === spec.timing);
  // 切点是两段剧情间的转场。分片不重叠、不丢弃，也不去掉任何片内标记。
  return [parts.slice(0,spec.split), parts.slice(spec.split)].map(group => {
    const target = Math.ceil(Math.max(...group.map(p=>p.ms))/1000);
    const lines = ["#EXTM3U","#EXT-X-VERSION:3","#EXT-X-PLAYLIST-TYPE:VOD",
      "#EXT-X-TARGETDURATION:"+target,"#EXT-X-MEDIA-SEQUENCE:0"];
    for (const part of group) {
      if (part.discontinuity) lines.push("#EXT-X-DISCONTINUITY");
      lines.push("#EXTINF:"+(part.ms/1000).toFixed(3)+",",part.url);
    }
    return lines.join("\n")+"\n#EXT-X-ENDLIST\n";
  });
}

async function boundedText(response: Response) {
  ensure(response.body);
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8",{fatal:true});
  let text = "", size = 0;
  try {
    while (true) {
      const {done,value} = await reader.read();
      if (done) return text + decoder.decode();
      size += value.length;
      ensure(size <= cap);
      text += decoder.decode(value,{stream:true});
    }
  } finally {
    await reader.cancel().catch(()=>{});
  }
}

type Fetch = (url: string, init: RequestInit) => Promise<Response>;
export function storyRoute(origins: Record<string,string>, request: Fetch = fetch, records = editions) {
  const routes = new Map<string,{spec: Edition; index: number; entry: string}>();
  const pending = new Map<string,Promise<string[]>>(), cooldown = new Map<string,number>();
  for (const spec of records) {
    const entry = origins[spec.provider];
    if (typeof entry !== "string" || sha(entry) !== spec.entry) continue;
    const root = address(entry, entry, spec.origin);
    ensure(!root.search && spec.episodes.length === 2);
    spec.episodes.forEach((n,index)=>{
      const key = sha("bgm-"+spec.subject+"/"+n+"/"+spec.entry);
      routes.set("/media/chapters/"+key+".m3u8",{spec,index,entry});
    });
  }
  async function load(spec: Edition, entry: string) {
    const signal = AbortSignal.timeout(18000);
    let url = entry;
    for (let i=0; i<2; i++) {
      const response = await request(url,{signal,redirect:"manual",credentials:"omit",cache:"no-store"});
      if (response.status !== 200) {
        await response.body?.cancel();
        if ([401,403,429,503].includes(response.status)) cooldown.set(spec.entry,Date.now()+30*60_000);
        const next = response.headers.get("location");
        ensure(i===0 && spec.provider==="chang" && response.status===302 && next);
        url = address(next, entry, spec.origin).href;
        continue;
      }
      const body = await boundedText(response);
      if (i===0 && spec.provider==="dytt") {
        const lines = body.trim().split(/\r?\n/).filter(Boolean);
        ensure(lines.length===3 && lines[0]==="#EXTM3U" &&
          /^#EXT-X-STREAM-INF:PROGRAM-ID=1,BANDWIDTH=\d+,RESOLUTION=\d+x\d+$/.test(lines[1]));
        url = address(lines[2],entry,spec.origin).href;
        continue;
      }
      return splitStories(spec,url,body);
    }
    throw Error("合辑入口已改变");
  }
  return async (req: Request) => {
    const {pathname,search} = new URL(req.url);
    const route = routes.get(pathname);
    if (req.method !== "GET" && req.method !== "HEAD") return new Response(null,{status:405});
    if (!route || search) return new Response(null,{status:404});
    const {spec,entry,index} = route;
    const headers = {"Content-Type":"application/vnd.apple.mpegurl","Cache-Control":"private, no-store",
      "Access-Control-Allow-Origin":"*","X-Content-Type-Options":"nosniff"};
    if ((cooldown.get(spec.entry) ?? 0) > Date.now()) return new Response(null,{status:502,headers});
    let parts = pending.get(spec.entry);
    if (!parts) {
      parts = load(spec,entry).finally(()=>pending.delete(spec.entry));
      pending.set(spec.entry,parts);
    }
    try {
      const body = (await parts)[index];
      return new Response(req.method==="HEAD" ? null : body,{headers});
    } catch {
      cooldown.set(spec.entry,Math.max(cooldown.get(spec.entry) ?? 0,Date.now()+15000));
      return new Response(null,{status:502,headers});
    }
  };
}

const file = "./windowOrigins.json";
export const stories = storyRoute(existsSync(file) ? JSON.parse(readFileSync(file,"utf8")) : {});
