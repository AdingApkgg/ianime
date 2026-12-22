import { useEffect, useRef, useState } from "react";
import { Video, VideoPlayer, VideoSkin } from "@videojs/react/video";
import { I18nProvider } from "@videojs/react/i18n";
import "@videojs/react/i18n/locales/zh-CN/register";
import { Hls } from "@videojs/hlsjs-video";
import "@videojs/react/video/skin.css";
import { Radio, RotateCcw } from "lucide-react";
import { remember, resumeAt, type Episode, type Line } from "../lib/library";

type Props = {
  slug: string;
  episode: Episode;
  lines: Line[];
  onEnd: () => void;
};

function sessionId() {
  const bytes = crypto.getRandomValues(new Uint8Array(18));
  return Array.from(bytes, n => n.toString(16).padStart(2, "0")).join("");
}

function sameFile(a: Line, b: Line) {
  return !!a.asset_key && a.asset_key === b.asset_key && a.byte_length === b.byte_length;
}

export default function Player({ slug, episode, lines, onEnd }: Props) {
  const [selected, setSelected] = useState(0);
  const [active, setActive] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [sid, setSid] = useState(sessionId);
  const [error, setError] = useState(false);
  const [position] = useState(() => resumeAt(slug, episode.episode_key));
  const video = useRef<HTMLVideoElement>(null);
  const seek = useRef(position);
  const lastWrite = useRef(-1);
  const muted = useRef(false);
  const rate = useRef(1);
  const playing = useRef(true);
  const ready = useRef(false);
  const ended = useRef(false);
  const tried = useRef(new Set<number>());
  const line = lines[selected];
  const stream = line.asset_key ? "/online/" + slug + "/" + episode.episode_key + "/" + line.id + "/" + sid + ".mp4" : "";
  const src = stream || line.manifest;

  function flush() {
    const player = video.current;
    if (!player || ended.current || !ready.current || player.currentTime <= 0) return;
    seek.current = player.currentTime;
    remember(slug, episode.episode_key, player.currentTime, false);
  }

  function restart(index: number, automatic = false) {
    const player = video.current;
    if (player && ready.current && !ended.current) {
      muted.current = player.muted;
      rate.current = player.playbackRate;
      playing.current = automatic || error || !player.paused;
      flush();
    }
    if (ended.current) {
      seek.current = 0;
      playing.current = true;
    }
    if (!automatic) tried.current.clear();
    ready.current = false;
    ended.current = false;
    setError(false);
    setSelected(index);
    setActive(index);
    setSid(sessionId());
    setAttempt(n => n + 1);
  }

  async function choose(index: number) {
    if (error || !stream || !sameFile(line, lines[index])) {
      restart(index);
      return;
    }
    // 同版本只调整后续字节的来源，播放器、已缓冲内容和音轨都不重建。
    const response = await fetch(stream + "?prefer=" + lines[index].id,
      {method: "POST", signal: AbortSignal.timeout(4000)}).catch(() => null);
    if (response?.ok) setActive(index);
    else restart(index);
  }

  useEffect(() => {
    if (!stream) return;
    let stopped = false;
    const timer = setInterval(async () => {
      const el = video.current;
      if (!el || el.paused || document.hidden) return;
      const state = await fetch(stream + "?status", {signal: AbortSignal.timeout(1800)})
        .then(r => r.ok ? r.json() : null).catch(() => null);
      const index = lines.findIndex(l => l.id === state?.active);
      if (!stopped && index >= 0) setActive(index);
    }, 2500);
    return () => { stopped = true; clearInterval(timer); };
  }, [stream, lines]);

  useEffect(() => {
    const el = video.current;
    if (!el) return;
    let retired = false;
    let engine: Hls | null = null;
    let lastProgress = performance.now();
    const progress = () => { lastProgress = performance.now(); };
    const fail = () => {
      if (retired || ended.current) return;
      retired = true;
      // 字节流内部已尝试同文件镜像。异构线路只能按时间点恢复，逐条尝试一次。
      lines.forEach((l,i) => { if (i === selected || sameFile(l, line)) tried.current.add(i); });
      const next = lines.findIndex((_,i) => !tried.current.has(i));
      if (next < 0) setError(true);
      else restart(next, true);
    };
    const stalled = setInterval(() => {
      if (retired || ended.current) return;
      if (ready.current && el.paused) return progress();
      const limit = !ready.current ? 20000 : stream ? 14000 : 9000;
      if (performance.now() - lastProgress > limit) fail();
    }, 1000);
    el.addEventListener("error", fail);
    el.addEventListener("timeupdate", progress);
    el.addEventListener("seeking", progress);
    el.addEventListener("playing", progress);
    window.addEventListener("pagehide", flush);
    if (line.quality === "MP4" || (line.quality !== "HLS" && /\.mp4(?:$|[?#])/i.test(src))) {
      el.src = src;
    } else if (Hls.isSupported()) {
      // 与采集器的解码检查保持一致。部分浏览器声明原生支持 HLS，却无法播放跨域分片。
      engine = new Hls();
      engine.on(Hls.Events.ERROR, (_, data) => { if (data.fatal) fail(); });
      engine.attachMedia(el);
      engine.loadSource(src);
    } else if (el.canPlayType("application/vnd.apple.mpegurl")) {
      el.src = src;
    } else fail();
    return () => {
      retired = true;
      clearInterval(stalled);
      window.removeEventListener("pagehide", flush);
      el.removeEventListener("error", fail);
      el.removeEventListener("timeupdate", progress);
      el.removeEventListener("seeking", progress);
      el.removeEventListener("playing", progress);
      if (!ended.current && ready.current && el.currentTime > 0)
        remember(slug, episode.episode_key, el.currentTime, false);
      engine?.destroy();
      el.removeAttribute("src");
      el.load();
    };
  }, [attempt, src, line.quality, slug, episode.episode_key]);

  return <>
    <div className="screen">
      <I18nProvider locale="zh-CN">
        <VideoPlayer key={attempt} title={episode.title}>
          <VideoSkin className="media-skin">
            <Video ref={video} playsInline preload="auto" poster={episode.thumbnail}
              onLoadedMetadata={event => {
                const el = event.currentTarget;
                if (ready.current || el !== video.current) return;
                if (seek.current > 0 && seek.current < el.duration) el.currentTime = seek.current;
                ready.current = true;
                el.muted = muted.current;
                el.playbackRate = rate.current;
                if (playing.current) void el.play().catch((e: DOMException) => {
                  if (el !== video.current || e.name !== "NotAllowedError") return;
                  el.muted = true;
                  void el.play().catch(() => {});
                });
              }}
              onPlaying={() => { setError(false); ended.current = false; }}
              onPause={flush}
              onTimeUpdate={event => {
                const now = Math.floor(event.currentTarget.currentTime);
                if (now !== lastWrite.current) {
                  lastWrite.current = now;
                  flush();
                }
              }}
              onEnded={() => {
                ended.current = true;
                remember(slug, episode.episode_key, episode.duration_seconds, true);
                onEnd();
              }}
            />
          </VideoSkin>
        </VideoPlayer>
      </I18nProvider>
      {error && <div className="failed" role="alert">
        <p>所有线路暂时不可用</p>
        <button className="primary" onClick={() => restart(0)}><RotateCcw size={16}/>重试</button>
      </div>}
    </div>
    <div className="sources">
      <span><Radio size={18}/> 播放线路</span>
      {lines.map((item, index) => <button key={item.id} aria-pressed={index === active}
        onClick={() => {if (index !== active || error) void choose(index);}}>
        {item.name} <small>{item.quality}</small>
      </button>)}
    </div>
  </>;
}
