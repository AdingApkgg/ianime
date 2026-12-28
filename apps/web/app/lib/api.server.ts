import createClient from "openapi-fetch";
import type { paths } from "./schema";
import { editionLines, timedLines } from "./edition.server";
import { usableLines } from "./embedded";

const api = createClient<paths>({
  baseUrl: process.env.API_ORIGIN || "http://127.0.0.1:8080",
  fetch: async (request) => {
    try {
      return await fetch(request, { signal: AbortSignal.timeout(5000) });
    } catch {
      throw new Response(null, { status: 503 });
    }
  },
});

function read<T>({data, response}: {data?: T; response: Response}): T {
  if (data === undefined) throw new Response(null, {status: response.status === 404 ? 404 : 503});
  return data;
}

export async function catalog() {
  return read(await api.GET("/api/v1/series"));
}
export async function indexed() {
  return read(await api.GET("/api/v1/indexed"));
}
export async function pending(slug: string) {
  return read(await api.GET("/api/v1/series/{slug}/indexed", {params: {path: {slug}}}));
}
export async function detail(slug: string) {
  return read(await api.GET("/api/v1/series/{slug}", {params: {path: {slug}}}));
}
export async function lines(slug: string, key: string) {
  const sources = read(await api.GET("/api/v1/series/{slug}/episodes/{key}/lines", {
    params: {path: {slug, key}},
  }));
  return timedLines(slug, key, editionLines(slug, key, usableLines(slug, key, sources)));
}
