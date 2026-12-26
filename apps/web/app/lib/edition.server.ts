import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import type { Line } from "./library";

export const editionPath = /^\/media\/editions\/[a-f0-9]{64}\.m3u8$/;
const sha = (value: string) => createHash("sha256").update(value).digest("hex");

// 只读发布时核验的索引。来源更新或索引缺失时，单段节目沿用原线路。
// 两段节目由采集器直接验播完整索引，前半段不会作为备用播放地址。
export function editionLines(slug: string, key: string, lines: Line[], exists = existsSync) {
  if (slug !== "bgm-18692" || !/^[1-9]\d*$/.test(key)) return lines;
  return lines.map(line => {
    if (line.quality !== "HLS" || !line.manifest.startsWith("https://vip.lz-cdn17.com/")) return line;
    const id = sha(slug + "/" + key + "/" + sha(line.manifest));
    const path = "/media/editions/" + id + ".m3u8";
    return exists("./build/client" + path) ? {...line, manifest: path} : line;
  });
}
