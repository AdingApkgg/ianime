import { useSyncExternalStore } from "react";
import type { components } from "./schema";

export type Series = components["schemas"]["Series"];
export type Detail = components["schemas"]["Detail"];
export type Episode = components["schemas"]["Episode"];
export type Line = components["schemas"]["PlaybackLine"];
export type Progress = { key: string; time: number; updated: number; ended: boolean };
type Library = {
  follows: string[];
  cast:string[]; favorites:string[]; likes:string[];
  history: Record<string, Progress>;
  episodes: Record<string, Progress>;
};
const key = "ianime:library:v1";
const empty: Library = { follows: [], cast:[], favorites:[], likes:[], history: {}, episodes: {} };
let current = empty;
let previous: string | null | undefined;
const listeners = new Set<() => void>();

function readLibrary() {
  try {
    const saved = localStorage.getItem(key);
    if (previous !== saved) {
      const parsed = saved ? JSON.parse(saved) : null;
      current = Array.isArray(parsed?.follows) && parsed?.history && parsed?.episodes ? {
        ...parsed,
        cast:Array.isArray(parsed.cast) ? parsed.cast : [],
        favorites:Array.isArray(parsed.favorites) ? parsed.favorites : [],
        likes:Array.isArray(parsed.likes) ? parsed.likes : [],
      } : empty;
      previous = saved;
    }
  } catch { /* 禁用存储时仍可在当前页面内追番和续播。 */ }
  return current;
}

function notify() {
  listeners.forEach(callback => callback());
}
function subscribe(callback: () => void) {
  listeners.add(callback);
  window.addEventListener("storage", callback);
  return () => {
    listeners.delete(callback);
    window.removeEventListener("storage", callback);
  };
}
export function useLibrary() {
  return useSyncExternalStore(subscribe, readLibrary, () => empty);
}
function write(value: Library) {
  current = value;
  try {
    const next = JSON.stringify(value);
    localStorage.setItem(key, next);
    previous = next;
  } catch { /* 内存状态仍然可用。 */ }
  notify();
}
export function toggle(slug: string) {
  const lib = readLibrary();
  write({ ...lib, follows: lib.follows.includes(slug)
    ? lib.follows.filter(x => x !== slug) : [...lib.follows, slug] });
}
export function remember(slug: string, ep: string, time: number, ended: boolean) {
  if (!Number.isFinite(time) || time < 0) return;
  const lib = readLibrary();
  const progress = { key: ep, time, ended, updated: Date.now() };
  write({ ...lib, history: { ...lib.history, [slug]: progress },
    episodes: { ...lib.episodes, [watchPath(slug, ep)]: progress } });
}
export const resumeAt = (slug: string, ep: string) => {
  const saved = readLibrary().episodes[watchPath(slug, ep)];
  return saved && !saved.ended ? saved.time : 0;
};
export const watchPath = (slug: string, ep: string) => "/anime/" + slug + "/" + ep;

export function adjacentEpisode(keys: string[], key: string, offset: -1 | 1) {
  if (!/^[1-9]\d{0,5}$/.test(key)) return;
  const target = String(Number(key) + offset);
  return target !== "0" && keys.includes(target) ? target : undefined;
}

export function resumeEpisode(keys: string[], last?: Progress): {key:string | undefined; resume:boolean} {
  if (last && keys.includes(last.key)) {
    const key = last.ended ? adjacentEpisode(keys, last.key, 1) : last.key;
    if (key) return {key, resume:true};
  }
  return {key:keys[0], resume:false};
}

export const clock = (s: number) => Math.floor(s / 60).toString().padStart(2, "0")
  + ":" + Math.floor(s % 60).toString().padStart(2, "0");

export type SavedKind = "cast" | "favorites" | "likes";
export function mark(kind:SavedKind,value:string) {
  const lib=readLibrary();
  const old=lib[kind];
  write({...lib,[kind]:old.includes(value) ? old.filter(item=>item!==value) : [value,...old]});
}

export function clearPersonal(kind:SavedKind | "history") {
  const lib=readLibrary();
  write(kind==="history" ? {...lib,history:{},episodes:{}} : {...lib,[kind]:[]});
}
