import type { Line } from "./app/lib/library";

// 只在同一个已核验的媒体对象内接续，绝不拼接不同编码、语言或剪辑的字节。
type Session = {
  selected: number;
  asset: string;
  length: number;
  active?: number;
  changed: number;
  failures: number;
  last: number;
  readers: Set<AbortController>;
};
const sessions = new Map<string, Session>();
const missing = () => new Response(null, {status: 404});
const headers = { "Cache-Control": "private, no-store" };

export function parseRange(range: string | null, size: number) {
  if (!range) return { start: 0, end: size - 1 };
  const parts = /^bytes=(\d*)-(\d*)$/.exec(range);
  if (!parts || !(parts[1] || parts[2])) return null;
  const start = parts[1] ? Number(parts[1]) : Math.max(size - Number(parts[2]), 0);
  const end = parts[1] && parts[2] ? Math.min(Number(parts[2]), size-1) : size-1;
  if (start > end || start < 0 || end >= size) return null;
  return { start, end };
}

function trusted(line: Line) {
  const url = new URL(line.manifest);
  return url.protocol === "https:" && !url.port && !url.username && !url.password &&
    /^[a-z0-9]+\.[a-z]{2}\.archive\.org$/.test(url.hostname) &&
    /^\/\d+\/items\/[a-z0-9_.-]+\/[^/]+\.mp4$/i.test(url.pathname);
}

export async function online(request: Request, api: string, upstream = fetch) {
  const {pathname, searchParams} = new URL(request.url);
  const match = /^\/online\/([a-z0-9-]+)\/([a-z0-9-]+)\/(\d+)\/([a-f0-9-]{36})\.mp4$/.exec(pathname);
  if (!match || request.headers.get("sec-fetch-site") === "cross-site") return missing();
  const [, slug, key, initial] = match;
  const now = Date.now();
  const existing = sessions.get(pathname);
  if (request.method === "GET" && searchParams.has("status")) {
    if (!existing) return missing();
    return Response.json({ active: existing.active, failures: existing.failures }, {headers});
  }
  const response = await fetch(api + "/api/v1/series/" + slug + "/episodes/" + key + "/lines",
    {signal: AbortSignal.timeout(5000)});
  if (!response.ok) return new Response(null, {status: response.status});
  const sources = await response.json() as Line[];
  const first = sources.find(l => existing
    ? l.asset_key === existing.asset && l.byte_length === existing.length && trusted(l)
    : l.id === Number(initial));
  if (!first?.asset_key?.startsWith("ia:") || !first.byte_length || !trusted(first)) return missing();
  const size = first.byte_length;
  const mirrors = sources.filter(l => l.asset_key === first.asset_key && l.byte_length === size && trusted(l));
  if (request.method === "POST") {
    const id = Number(searchParams.get("prefer"));
    if (!existing || !mirrors.some(l => l.id === id)) return missing();
    existing.selected = id;
    existing.changed++;
    for (const reader of existing.readers) reader.abort();
    return new Response(null, {status: 204, headers});
  }
  if (!["GET","HEAD"].includes(request.method)) return missing();
  const range = request.headers.get("range");
  const bounds = parseRange(range, size);
  if (!bounds) return new Response(null, {status:416, headers:{"Content-Range":"bytes */" + size}});
  const {start,end} = bounds;
  const meta = new Headers({
    ...headers, "Accept-Ranges": "bytes", "Content-Type": "video/mp4",
    "Content-Length": String(end-start+1),
  });
  if (range) meta.set("Content-Range", `bytes ${start}-${end}/${size}`);
  const opts = {status: range ? 206 : 200, headers: meta};
  if (request.method === "HEAD") return new Response(null, opts);
  for (const [id, previous] of sessions) {
    if (previous.last < now-600000 && !previous.readers.size) sessions.delete(id);
  }
  if (!existing && sessions.size >= 4096) return new Response(null, {status:503});
  const session: Session = existing ?? {
    selected: first.id, asset: first.asset_key, length: size, changed: 0, failures: 0, readers: new Set(), last: now,
  };
  session.last = now;
  sessions.set(pathname, session);

  type Connection = {
    line: Line;
    through: number;
    controller: AbortController;
    reader?: ReadableStreamDefaultReader<Uint8Array>;
  };
  let cursor = start;
  let cancelled = false;
  let version = session.changed;
  let current: Connection | undefined;
  const open = new Set<Connection>();
  const failed = new Set<number>();
  let retry = true;
  let lastGood: Line | undefined;
  function connect(line: Line, through = end) {
    const conn = {line, through, controller: new AbortController()};
    session.readers.add(conn.controller);
    open.add(conn);
    return conn;
  }
  function drop(conn: Connection) {
    if (!open.delete(conn)) return;
    session.readers.delete(conn.controller);
    conn.controller.abort();
    void conn.reader?.cancel().catch(() => {});
  }
  function stop() {
    cancelled = true;
    for (const conn of open) drop(conn);
    request.signal.removeEventListener("abort", stop);
  }
  request.signal.addEventListener("abort", stop, {once:true});
  if (request.signal.aborted) stop();

  async function read(conn: Connection, offset = cursor) {
    const {controller, line, through} = conn;
    const timeout = setTimeout(() => controller.abort(), 9000);
    try {
      if (!conn.reader) {
        const res = await upstream(line.manifest, {
          headers: {Range: `bytes=${offset}-${through}`, "Accept-Encoding": "identity"},
          redirect: "error", signal: controller.signal,
          ...(process.env.IANIME_MEDIA_PROXY ? {proxy: process.env.IANIME_MEDIA_PROXY} : {}),
        });
        if (res.status !== 206 || !res.body ||
          res.headers.get("content-range") !== `bytes ${offset}-${through}/${size}` ||
          (res.headers.has("content-length") && Number(res.headers.get("content-length")) !== through-offset+1)) {
          void res.body?.cancel().catch(() => {});
          throw new Error("镜像响应不匹配");
        }
        conn.reader = res.body.getReader();
      }
      const chunk = await conn.reader.read();
      if (controller.signal.aborted || chunk.done || !chunk.value.length || offset+chunk.value.length > through+1)
        throw new Error("镜像提前中断");
      return {conn, bytes: chunk.value};
    } catch {
      if (open.has(conn) && !cancelled && version === session.changed) {
        failed.add(line.id);
        session.failures++;
      }
      drop(conn);
      return null;
    } finally {
      clearTimeout(timeout);
    }
  }

  // 持续低速时提前接通备用节点。只保留跨过当前偏移的一块，播放正常时不持续双读。
  type Standby = {
    conn: Connection;
    offset: number;
    bytes?: Uint8Array;
    reading: boolean;
  };
  let standby: Standby | undefined;
  let sampleTime = Date.now();
  let sampleStart = start;
  let warmed = false;
  function cool() {
    if (standby) drop(standby.conn);
    standby = undefined;
  }
  async function align(spare: Standby) {
    if (spare.reading) return;
    spare.reading = true;
    while (spare === standby && open.has(spare.conn) && !cancelled) {
      if (spare.bytes) {
        if (spare.offset + spare.bytes.length > cursor) break;
        spare.offset += spare.bytes.length;
      }
      spare.bytes = undefined;
      if (spare.offset > spare.conn.through) break;
      const result = await read(spare.conn, spare.offset);
      if (!result) break;
      spare.bytes = result.bytes;
    }
    spare.reading = false;
  }
  function prepare(conn: Connection) {
    if (standby) {
      if (cursor > standby.conn.through || !open.has(standby.conn)) cool();
      else void align(standby);
      return;
    }
    const elapsed = Date.now() - sampleTime;
    if (elapsed < 2500 || warmed || end - cursor < 1024*1024) return;
    const slow = (cursor - sampleStart) * 1000 / elapsed < 480*1024;
    sampleTime = Date.now();
    sampleStart = cursor;
    if (!slow) return;
    const other = mirrors.find(l => l.id !== conn.line.id && !failed.has(l.id));
    if (!other) return;
    warmed = true;
    standby = {conn:connect(other, Math.min(cursor + 8*1024*1024 - 1, end)), offset:cursor, reading:false};
    void align(standby);
  }
  function takeStandby() {
    if (!standby?.bytes || !open.has(standby.conn)) return null;
    const {conn,bytes,offset} = standby;
    if (offset > cursor || offset + bytes.length <= cursor) return null;
    standby = undefined;
    return {conn, bytes:bytes.subarray(cursor-offset)};
  }

  // 保留慢连接直到备用请求有可用的首块。
  let raceAfter = 0;
  async function next(conn: Connection) {
    const alternate = mirrors.find(l => l.id !== conn.line.id && !failed.has(l.id));
    if (!alternate || (!standby && Date.now() < raceAfter)) return read(conn);
    const primary = read(conn);
    let timer: ReturnType<typeof setTimeout>;
    const grace = new Promise<"slow">(resolve => {
      timer = setTimeout(() => resolve("slow"), conn.reader ? 1000 : 1600);
    });
    const early = await Promise.race([primary, grace]);
    clearTimeout(timer!);
    if (early !== "slow" && early) return early;
    if (cancelled || version !== session.changed) return null;
    const ready = takeStandby();
    if (ready) {
      raceAfter = Date.now() + 8000;
      return ready;
    }
    cool();
    if (!early) return null;
    raceAfter = Date.now() + 8000;
    const backup = read(connect(alternate));
    const winner = await Promise.race([primary, backup]);
    if (winner) return winner;
    const [a,b] = await Promise.all([primary,backup]);
    return a ?? b;
  }

  const body = new ReadableStream<Uint8Array>({
    async pull(out) {
      while (!cancelled && cursor <= end) {
        if (version !== session.changed) {
          cool();
          for (const conn of open) drop(conn);
          current = undefined;
          version = session.changed;
          raceAfter = 0;
          failed.clear();
          lastGood = undefined;
        }
        if (!current) {
          let line = mirrors.find(l => l.id === session.selected && !failed.has(l.id))
            ?? mirrors.find(l => !failed.has(l.id));
          // 避免最后一个已送达数据的连接闪断时把错误传到浏览器。
          if (!line && lastGood && retry) {
            retry = false;
            line = lastGood;
          }
          if (!line) {
            stop();
            out.error(new Error("所有同版本镜像均不可用"));
            return;
          }
          current = connect(line);
        }
        const result = await next(current);
        if (cancelled) return;
        if (version !== session.changed) continue;
        if (!result) {
          current = undefined;
          continue;
        }
        current = result.conn;
        for (const conn of open) if (conn !== current && conn !== standby?.conn) drop(conn);
        lastGood = current.line;
        session.active = session.selected = current.line.id;
        session.last = Date.now();
        cursor += result.bytes.length;
        out.enqueue(result.bytes);
        if (cursor > end) {
          out.close();
          stop();
        } else if (cursor > current.through) {
          drop(current);
          current = undefined;
        } else prepare(current);
        return;
      }
    },
    cancel: stop,
  });
  return new Response(body, opts);
}
