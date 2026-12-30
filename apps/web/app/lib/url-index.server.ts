import { readFileSync } from "node:fs";
import { publicPath, type TitleRef } from "./urls";

// 只有 Bun 入口和推送服务需要按旧键反查短号，客户端只接收当前展示的卡片。
const file=process.env.IANIME_POPULAR;
export const positions=new Map((file ? JSON.parse(readFileSync(file,"utf8")) as TitleRef[] : [])
  .map(row=>[row.slug,row.position!]));
export function messagePath(url:string) {
  return publicPath(url,positions) ?? url;
}
