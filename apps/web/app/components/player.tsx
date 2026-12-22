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

export default function Player({ slug, episode, lines, onEnd }: Props) {
  const [selected, setSelected] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState(false);
  const [position] = useState(() => resumeAt(slug, episode.episode_key));
  const video = useRef<HTMLVideoElement>(null);
  const seek = useRef(position);
  const lastWrite = useRef(-1);
  const muted = useRef(false);
  const playing = useRef(true);
  const ready = useRef(false);
  const ended = useRef(false);
  const line = lines[selected];

  function flush() {
    const player = video.current;
    if (!player || ended.current || !ready.current || player.currentTime <= 0) return;
    remember(slug, episode.episode_key, player.currentTime, false);
  }

  // 在请求清单之前注册错误处理，避免快速 404 早于 React 拿到适配器。
  useEffect(() => {
    const el = video.current;
    if (!el) return;
    if (el.canPlayType("application/vnd.apple.mpegurl")) {
      el.src = line.manifest;
      return () => { el.removeAttribute("src"); el.load(); };
    }
    if (!Hls.isSupported()) {
      setError(true);
      return;
    }
    const engine = new Hls();
    engine.on(Hls.Events.ERROR, (_, data) => {
      if (data.fatal) setError(true);
    });
    engine.attachMedia(el);
    engine.loadSource(line.manifest);
    return () => engine.destroy();
  }, [attempt, line.manifest]);

  useEffect(() => {
    // 切集、离开页面前保存当前集。卸载时 ref 可能已经清空。
    const el = video.current;
    window.addEventListener("pagehide", flush);
    return () => {
      window.removeEventListener("pagehide", flush);
      if (el && !ended.current && ready.current && el.currentTime > 0)
        remember(slug, episode.episode_key, el.currentTime, false);
    };
  }, [attempt, selected, slug, episode.episode_key]);

  function switchLine(index: number) {
    const player = video.current;
    if (player && ready.current && !ended.current) {
      seek.current = player.currentTime;
      muted.current = player.muted;
      playing.current = error || !player.paused;
      flush();
    }
    if (ended.current) {
      seek.current = 0;
      playing.current = true;
    }
    ready.current = false;
    ended.current = false;
    setError(false);
    setSelected(index);
    setAttempt(n => n + 1);
  }

  return <>
    <div className="screen">
      <I18nProvider locale="zh-CN">
        <VideoPlayer key={attempt} title={episode.title}>
          <VideoSkin className="media-skin">
            <Video ref={video} playsInline preload="auto"
              poster={episode.thumbnail}
              onError={() => setError(true)}
              onLoadedMetadata={event => {
                const el = event.currentTarget;
                if (ready.current || el !== video.current) return;
                if (seek.current > 0 && seek.current < el.duration) el.currentTime = seek.current;
                ready.current = true;
                el.muted = muted.current;
                if (playing.current) void el.play().catch((e: DOMException) => {
                  if (el !== video.current || e.name !== "NotAllowedError") return;
                  el.muted = true;
                  void el.play().catch(() => {});
                });
              }}
              onPlaying={() => {setError(false); ended.current = false;}}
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
        <p>当前线路播放失败</p>
        <button className="primary" onClick={() => switchLine(selected)}><RotateCcw size={16}/>重试</button>
      </div>}
    </div>
    <div className="sources">
      <span><Radio size={18}/> 播放线路</span>
      {lines.map((item, index) => <button key={item.name} aria-pressed={index === selected}
        onClick={() => {if (index !== selected) switchLine(index);}}>
        {item.name} <small>{item.quality}</small>
      </button>)}
    </div>
  </>;
}
