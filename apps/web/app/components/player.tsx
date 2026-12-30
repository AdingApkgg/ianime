import { useEffect, useRef, useState } from "react";
import { Video, VideoPlayer, VideoSkin } from "@videojs/react/video";
import { I18nProvider } from "@videojs/react/i18n";
import "@videojs/react/i18n/locales/zh-CN/register";
import { Hls } from "@videojs/hlsjs-video";
import "@videojs/react/video/skin.css";
import { Radio, RotateCcw } from "lucide-react";
import { remember, resumeAt, type Episode, type Line } from "../lib/library";
import { hlsBudgets, manifestPolicy, nextLine, recordLine, slowFragment, switchOnError,
  watchDelivery, withoutForbiddenRetry, type FragmentTransfer } from "../lib/line-health";
import { timeline, programTime, sourceTime, verifiedTimeline, type Timeline } from "../lib/program-time";
import { embeddedSource } from "../lib/embedded";

type Props = {
  slug: string;
  episode: Episode;
  lines: Line[];
  manualOnly?: boolean;
  onEnd: () => void;
  onMode?: (mode: "episode" | "alternate" | "embed") => void;
};

function sessionId() {
  const bytes = crypto.getRandomValues(new Uint8Array(18));
  return Array.from(bytes, n => n.toString(16).padStart(2, "0")).join("");
}

function sameFile(a: Line, b: Line) {
  return !!a.asset_key && a.asset_key === b.asset_key && a.byte_length === b.byte_length;
}

export default function Player({ slug, episode, lines, manualOnly = false, onEnd, onMode }: Props) {
  const [selected, setSelected] = useState(() => nextLine(lines));
  const [active, setActive] = useState(selected);
  const [attempt, setAttempt] = useState(0);
  const [sid, setSid] = useState(sessionId);
  const [error, setError] = useState(false);
  const [position] = useState(() => manualOnly ? 0 : resumeAt(slug, episode.episode_key));
  const video = useRef<HTMLVideoElement>(null);
  const seek = useRef(position);
  // 合辑的时间轴可能包含相邻集，进度只在当前播放页的这一条线路内有效。
  const alternatePositions = useRef(new Map<number, number>());
  const programPosition = useRef(position);
  const offset = useRef<Timeline | undefined>(undefined);
  const lastWrite = useRef(-1);
  const muted = useRef(false);
  const rate = useRef(1);
  const playing = useRef(!manualOnly);
  const ready = useRef(false);
  const ended = useRef(false);
  const switching = useRef(false);
  const manual = useRef(false);
  const choice = useRef(0);
  const tried = useRef(new Set<number>());
  const line = lines[selected];
  const [part, setPart] = useState(0);
  const external = embeddedSource(slug, episode.episode_key, line);
  const frame = external?.parts[part] ?? external;
  const mode = frame ? "embed" : line.alternateCut || manualOnly ? "alternate" : "episode";
  useEffect(() => { onMode?.(mode); }, [onMode, mode]);
  const stream = line.asset_key ? "/online/" + slug + "/" + episode.episode_key + "/" + line.id + "/" + sid + ".mp4" : "";
  const src = stream || line.manifest;

  function flush() {
    const player = video.current;
    if (!player || ended.current || !ready.current || player.currentTime <= 0) return;
    seek.current = programTime(player.currentTime, offset.current);
    if (mode !== "episode") {
      alternatePositions.current.set(line.id, seek.current);
      return;
    }
    programPosition.current = seek.current;
    remember(slug, episode.episode_key, seek.current, false);
  }

  function restart(index: number, automatic = false) {
    choice.current++;
    switching.current = true;
    const player = video.current;
    if (player && ready.current && !ended.current) {
      muted.current = player.muted;
      rate.current = player.playbackRate;
      // 原生媒体错误也会触发暂停，此时沿用出错前的播放意图。
      if (!automatic || !player.error) playing.current = error || !player.paused;
      flush();
    }
    if (ended.current) {
      seek.current = 0;
      playing.current = true;
    }
    if (lines[index].alternateCut) seek.current = alternatePositions.current.get(lines[index].id) ?? 0;
    else if (line.alternateCut) seek.current = programPosition.current;
    if (lines[index].wrongEpisode) playing.current = false;
    manual.current = !automatic;
    if (!automatic) tried.current.clear();
    ready.current = false;
    ended.current = false;
    setError(false);
    if (index !== selected) setPart(0);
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
    const request = ++choice.current;
    const player = video.current;
    const response = await fetch(stream + "?prefer=" + lines[index].id,
      {method: "POST", signal: AbortSignal.timeout(4000)}).catch(() => null);
    if (choice.current !== request || player !== video.current) return;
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
    offset.current = undefined;
    switching.current = false;
    let retired = false;
    let engine: Hls | null = null;
    let lastProgress = performance.now();
    const progress = () => { if (ready.current) lastProgress = performance.now(); };
    const seeking = () => {
      if (retired || switching.current || !ready.current || el !== video.current) return;
      // 拖动后下一片可能立刻被拒绝，此时还没有下一次 timeupdate。
      if (Number.isFinite(el.currentTime)) {
        seek.current = programTime(el.currentTime, offset.current);
        if(el.paused)flush();
      }
      progress();
    };
    const mp4 = line.quality === "MP4" || (line.quality !== "HLS" && /\.mp4(?:$|[?#])/i.test(src));
    const another = lines.some((item, i) =>
      !item.alternateCut && item.quality !== "EMBED" && !tried.current.has(i) && i !== selected && item.manifest !== src);
    const budget = hlsBudgets(manual.current, another);
    const monitor = watchDelivery(line, manual.current, another, lines.some((item,i) =>
      !tried.current.has(i) && !item.alternateCut && !!embeddedSource(slug,episode.episode_key,item)));
    let fragment: {stats: FragmentTransfer} | undefined;
    const supported = mp4 || Hls.isSupported() || !!el.canPlayType("application/vnd.apple.mpegurl");
    const fail = () => {
      if (retired || switching.current || ended.current || el !== video.current) return;
      retired = true;
      switching.current = true;
      choice.current++;
      if (supported && !manualOnly) recordLine(line, true);
      // 字节流内部已尝试同文件镜像。异构线路只能按时间点恢复，逐条尝试一次。
      lines.forEach((l,i) => {
        if (i === selected || sameFile(l, line) || (!stream && l.manifest === src)) tried.current.add(i);
      });
      const next = nextLine(lines, tried.current);
      if (next < 0) {
        flush();
        el.pause();
        setError(true);
      }
      else restart(next, true);
      // 在当前事件内停止拉流，先让 restart 保存停止前的时间点和播放设置。
      engine?.stopLoad();
    };
    const stalled = setInterval(() => {
      if (retired || ended.current) return;
      // 暂停后拖动也要等目标帧。只有定位完成的普通暂停才停止卡顿计时。
      if (ready.current && el.paused && !el.seeking) return progress();
      const limit = !ready.current ? (mp4 ? 20000 : budget.startup)
        : stream ? 14000 : mp4 ? 9000 : budget.stall;
      const now = performance.now(), wait = now - lastProgress;
      if (wait > limit || (monitor && engine && slowFragment(wait, now, fragment?.stats))) fail();
    }, 1000);
    el.addEventListener("error", fail);
    el.addEventListener("timeupdate", progress);
    el.addEventListener("seeking", seeking);
    el.addEventListener("playing", progress);
    window.addEventListener("pagehide", flush);
    if (mp4) {
      el.src = src;
    } else if (Hls.isSupported()) {
      // 与采集器的解码检查保持一致。部分浏览器声明原生支持 HLS，却无法播放跨域分片。
      // 清单请求遭到拒绝时可能只收到非致命网络错误。让本集的换线逻辑统一控制次数。
      const defaults = Hls.DefaultConfig;
      const resume = seek.current;
      const startPosition = resume > 0 && resume < episode.duration_seconds ? resume : -1;
      engine = new Hls({
        startPosition,
        autoStartLoad: resume <= 0,
        manifestLoadPolicy: manifestPolicy(budget),
        playlistLoadPolicy: withoutForbiddenRetry(defaults.playlistLoadPolicy),
        fragLoadPolicy: withoutForbiddenRetry(defaults.fragLoadPolicy),
        keyLoadPolicy: withoutForbiddenRetry(defaults.keyLoadPolicy),
      });
      engine.on(Hls.Events.ERROR, (_, data) => {
        if (switchOnError(data.fatal, data.details, ready.current, data)) fail();
      });
      if (monitor) engine.on(Hls.Events.FRAG_LOADING, (_, {frag}) => {
        // hls.js 在加载开始后才替换 stats。每次取当前引用，不跟踪字幕、音轨或预览图。
        if (frag.type === "main" && frag.sn !== "initSegment") fragment = frag;
      });
      const setTimeline = ({live, fragments, totalduration}: NonNullable<Hls["levels"][number]["details"]>) => {
        offset.current = live ? undefined : line.timing
          ? verifiedTimeline(line.timing, fragments)
          : timeline(slug, episode.episode_key, src, fragments);
        return offset.current ? sourceTime(resume, offset.current, totalduration) : startPosition;
      };
      let waitingForLevel = false;
      // 单层清单在 MANIFEST_PARSED 时就能选片，等 loadedmetadata 会先下载原时间的分片。
      if (resume > 0) engine.once(Hls.Events.MANIFEST_PARSED, (_, data) => {
        if (retired || el !== video.current) return;
        const details = data.levels[data.firstLevel]?.details;
        waitingForLevel = !details;
        engine?.startLoad(details ? setTimeline(details) : startPosition);
      });
      // 主清单要等变体分片表。只校正首次定位，后续刷新或切码率不能跳回旧进度。
      engine.on(Hls.Events.LEVEL_UPDATED, (_, data) => {
        if (retired || el !== video.current) return;
        const target = setTimeline(data.details);
        if (!waitingForLevel) return;
        waitingForLevel = false;
        if (!ready.current && target !== startPosition) engine?.startLoad(target);
      });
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
      el.removeEventListener("seeking", seeking);
      el.removeEventListener("playing", progress);
      // 站内切集会直接卸载旧播放器，和暂停、播完共用同一条进度边界。
      if (mode === "episode" && !ended.current && ready.current && el.currentTime > 0)
        remember(slug, episode.episode_key, programTime(el.currentTime, offset.current), false);
      engine?.destroy();
      el.removeAttribute("src");
      el.load();
    };
  }, [attempt, src, line.quality, slug, episode.episode_key, mode]);

  return <>
    <div className="screen">
      {frame ? <iframe key={attempt} className="embedded-video" src={frame.src}
        title={episode.title + " · 哔哩哔哩站外播放器"} sandbox="allow-scripts allow-same-origin"
        referrerPolicy="strict-origin-when-cross-origin" allow="autoplay; fullscreen; picture-in-picture"
        allowFullScreen/> : <I18nProvider locale="zh-CN">
        <VideoPlayer key={attempt} title={episode.title}>
          <VideoSkin className="media-skin">
            <Video ref={video} playsInline preload="auto" poster={episode.thumbnail}
              onLoadedMetadata={event => {
                const el = event.currentTarget;
                if (switching.current || ready.current || el !== video.current) return;
                const target = sourceTime(seek.current, offset.current, el.duration);
                if (target > 0 && target < el.duration) el.currentTime = target;
                ready.current = true;
                el.muted = muted.current;
                el.playbackRate = rate.current;
                if (playing.current) void el.play().catch((e: DOMException) => {
                  if (switching.current || el !== video.current || e.name !== "NotAllowedError") return;
                  el.muted = true;
                  void el.play().catch(() => {});
                });
              }}
              onPlay={event => {
                if (!switching.current && event.currentTarget === video.current) playing.current = true;
              }}
              onPlaying={event => {
                if (switching.current || event.currentTarget !== video.current) return;
                if (!manualOnly) recordLine(line, false);
                setError(false);
                ended.current = false;
              }}
              onPause={event => {
                const el = event.currentTarget;
                if (switching.current || el !== video.current || !ready.current) return;
                if (!el.error && !el.ended) playing.current = false;
                flush();
              }}
              onTimeUpdate={event => {
                if (switching.current || event.currentTarget !== video.current) return;
                const now = Math.floor(event.currentTarget.currentTime);
                if (now !== lastWrite.current) {
                  lastWrite.current = now;
                  flush();
                }
              }}
              onEnded={event => {
                if (switching.current || event.currentTarget !== video.current || ended.current) return;
                ended.current = true;
                if (mode !== "episode") {
                  alternatePositions.current.delete(line.id);
                  return;
                }
                programPosition.current = 0;
                remember(slug, episode.episode_key, episode.duration_seconds, true);
                onEnd();
              }}
            />
          </VideoSkin>
        </VideoPlayer>
      </I18nProvider>}
      {error && <div className="failed" role="alert">
        <p>{lines.some(item => item.alternateCut) ? "本集正篇暂时不可用" : "所有线路暂时不可用"}</p>
        <button className="primary" onClick={() => restart(nextLine(lines))}><RotateCcw size={16}/>重试</button>
      </div>}
    </div>
    <div className="sources">
      <span><Radio size={18}/> 播放线路</span>
      {lines.map((item, index) => <button key={item.id} aria-pressed={index === active}
        onClick={() => {if (index !== active || error) void choose(index);}}>
        {item.name} <small>{manualOnly || item.wrongEpisode ? "错集 · 手选" : item.alternateCut ? "合辑 · 手选" : item.quality === "EMBED" ? "嵌入" : item.quality}</small>
      </button>)}
    </div>
    {line.alternateCut && <div className="embed-note">
      <span>{line.wrongEpisode ?? "合辑的篇目顺序不同。"}进度只在本页保留，播完后停在本页。</span>
      <button type="button" onClick={() => restart(nextLine(lines))}>返回正篇</button>
    </div>}
    {frame && external && <div className="embed-note">
      {external.parts.length>1 && external.parts.map((piece,i)=>
        <button type="button" key={piece.src} aria-pressed={i===part} disabled={i===part}
          onClick={()=>setPart(i)}>{i===0?"前篇":"后篇"}</button>)}
      <span>请点播放器内的播放键。进度由哔哩哔哩管理。</span>
      <button type="button" onClick={() => restart(selected)}>重新加载</button>
      <a target="_blank" rel="noreferrer" href={frame.origin}>打开原视频</a>
    </div>}
  </>;
}
