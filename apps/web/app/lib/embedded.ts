import entries from "../../../../tools/import/embedded_players.json";
import type {Line} from "./library";

// 只接受已复核的站外播放器。不能把接口返回的任意地址传给 iframe。
export function embeddedSource(slug: string, key: string, line: Line) {
  if (line.quality !== "EMBED" || line.asset_key) return;
  const entry = entries.find(e => slug === "bgm-" + e.subject && key === String(e.episode));
  if (!entry || !/^(?:av[1-9]\d{0,15}|BV[0-9A-Za-z]{10})$/.test(entry.id)) return;
  const param = entry.id.startsWith("av") ? "aid=" + entry.id.slice(2) : "bvid=" + entry.id;
  const src = "https://player.bilibili.com/player.html?" + param + "&p=1&autoplay=0&danmaku=0";
  const origin = "https://www.bilibili.com/video/" + entry.id + "/";
  if (line.manifest === src && line.origin === origin) return {src,origin};
}

export function usableLines(slug: string, key: string, lines: Line[]) {
  return lines.filter(line => line.quality !== "EMBED" || embeddedSource(slug, key, line));
}
