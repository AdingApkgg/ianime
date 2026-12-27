"""《海风列车》原创矢量短片。离线渲染两集动画和两档独立 HLS。"""
import math
import random
import subprocess
import tempfile
from pathlib import Path

import gi
from PIL import Image

gi.require_version("Rsvg", "2.0")
from gi.repository import Rsvg

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "apps/web/public/art"
FPS, DURATION = 18, 24


def gradient(name, colors):
    stops = "".join(f'<stop offset="{i/(len(colors)-1)}" stop-color="{c}"/>'
                    for i, c in enumerate(colors))
    return f'<linearGradient id="{name}" x2="0" y2="1">{stops}</linearGradient>'


def landscape(night, t):
    rng = random.Random(24)
    sky = ["#090e38", "#213a83", "#5257a5", "#ee94ad"] if night else [
        "#153872", "#437fbd", "#ffac9e", "#ffe395"]
    water = ["#7761ab", "#263e80", "#091b3a"] if night else [
        "#f99877", "#3678a7", "#112d54"]
    glow = "#c9edff" if night else "#fff9c6"
    s = ['<svg width="1280" height="720" viewBox="0 0 1600 900" xmlns="http://www.w3.org/2000/svg">',
         gradient("sky", sky), gradient("sea", water),
         gradient("glass", ["#173555", "#5588a4", "#f7c88a"] if not night else ["#855772", "#ffb869", "#ffec98"]),
         gradient("body", ["#fef1cf", "#f6bd91"] if not night else ["#abbbe6", "#687fb1"]),
         '<rect width="1600" height="500" fill="url(#sky)"/>',
         '<rect y="477" width="1600" height="423" fill="url(#sea)"/>']
    add = s.append
    for _ in range(130 if night else 24):
        x, y = rng.randrange(1600), rng.randrange(320)
        r = 1.3 + math.sin(x+t*2)
        add(f'<path fill="white" opacity=".8" d="M{x} {y}l{r} {r} -{r} {r} -{r} -{r}Z"/>')
    # 斜穿天空的尾迹
    for y in [0, 5]:
        add(f'<path d="M580 {340+y}L1370 {y}" stroke="{glow}" stroke-width="2" opacity=".65"/>')
    sun_y = 254 if night else 361 + t*2
    for r, alpha in [(220, .06), (140, .1), (96, .16), (72, 1)]:
        add(f'<circle cx="1120" cy="{sun_y}" r="{r}" fill="{glow}" opacity="{alpha}"/>')
    for i in range(21):
        x, y = rng.randrange(-100, 1600)+t*1.8, rng.randrange(100, 455)
        w = rng.randint(70, 380)
        col = "#ad9acb" if night else "#ffded1"
        add(f'<path fill="{col}" opacity=".4" d="M{x} {y}q{w/2} -14 {w} -11l{-w} 14Z"/>')
    # 积雨云的亮边、背光面与远山
    for x, y, size in [(180, 440, 2), (1520, 410, 2.7), (660, 434, 1.3), (1250, 452, .58)]:
        add(f'<g transform="translate({x-t*2} {y}) scale({size})">')
        for dx, dy, radius in [(-92, -10, 21), (-60, -22, 30), (-30, -50, 36),
                               (3, -81, 49), (45, -45, 30), (77, -15, 22)]:
            for d, c in enumerate(["#b9a9ce", "#615389", "#383970"] if night else
                                  ["#ffefba", "#ffb093", "#c07287"]):
                add(f'<circle cx="{dx+d*5}" cy="{dy+d*9}" r="{radius}" fill="{c}"/>')
        add('</g>')
    for i, color in enumerate(["#806197", "#434f80", "#233953"]):
        points = " ".join(f"{x},{min(489, int(463+20*i-abs(x-1110)*.16+rng.randrange(-15,16)))}"
                          for x in range(0, 1620, 30))
        add(f'<polygon points="0,500 {points} 1620,500" fill="{color}"/>')
    for i in range(290):
        y = rng.randrange(500, 900)
        x = rng.randrange(1600) if i % 2 else int(rng.gauss(1120, 75 + .24*(y-500)))
        x += 7*math.sin(t*2 + i)
        add(f'<path d="M{x} {y}h{rng.randrange(5,70)}" stroke="{glow}" stroke-width="{rng.randint(1,4)}" opacity="{.48 if i%2==0 else .18}"/>')
    # 海岬与灯塔
    add('<path fill="#162c4d" d="M1290 508l57-22 59-5 28-14 43 7 44-24 80-6v70Z"/>')
    add('<path fill="#ffe4bb" d="M1395 480l10-101h22l10 101Z"/><path fill="#b44654" d="M1398 455l3-19h30l3 19Zm5-39 2-18h22l2 18Z"/>')
    add('<path fill="#233354" d="M1392 389h48v-6h-8v-22h8l-24-18-24 18h8v22h-8Z"/>')
    add(f'<rect x="1404" y="364" width="24" height="15" fill="{glow}"/>')
    if night:
        add(f'<path fill="#fffacd" opacity=".22" d="M1410 374L{1410+550*math.sin(t)} 293v115Z"/>')
    for i in range(8):
        x, y = 680+i*26+t*9, 270+32*math.sin(i*2)+10*math.cos(t)
        h = 7*math.sin(t*4+i)
        add(f'<path d="M{x} {y}q-4 -6 -16 {-h}M{x} {y}q6 -8 14 {-h}" fill="none" stroke="#273455" stroke-width="3"/>')
    # 桥、架空线和沿轨道匀速行驶的车厢
    add('<path fill="#14253f" d="M0 635h1600v24H0Z"/>')
    for x in range(-120, 1630, 232):
        add(f'<path d="M{x} 650v230m0-210 230 95m-230 0 230-95" stroke="#192943" stroke-width="16"/>')
    for y in [259, 273, 345]:
        add(f'<path d="M-100 {y}q405 132 815 12t820 0l90 28" stroke="#292e49" fill="none" stroke-width="3"/>')
    for x in [715, 1535]:
        add(f'<path d="M{x} 642V206m-54 56h108m-91 28h78m-29 67h71" stroke="#182439" stroke-width="11"/>')
        for d in [-44, -26, 28, 44]:
            add(f'<path d="M{x+d} 260v-22" stroke="#1d2945" stroke-width="6"/>')
    train_x = 400+t*53 if not night else 1370-t*50
    add(f'<g transform="translate({train_x} 514)">')
    for i in [0, 1]:
        add(f'<g transform="translate({i*337} 0)">')
        add('<rect x="15" y="93" width="305" height="28" rx="6" fill="#16233a"/>'
            '<path d="M30 9h271m-227 0v-15h55V9m80 0V-6h55V9" stroke="#434860" stroke-width="8"/>'
            '<rect y="7" width="332" height="101" rx="13" fill="url(#body)" stroke="#393a53" stroke-width="3"/>'
            '<path fill="#167578" d="M0 74h332v24H0zM1 65h330v5H1z"/>')
        for j in range(8):
            x = 9 + j*40
            add(f'<rect x="{x}" y="23" width="32" height="34" rx="4" fill="url(#glass)" stroke="#424962" stroke-width="3"/>')
            add(f'<path d="M{x+4} 41l11-15h6l-17 25Z" fill="#fff" opacity=".26"/>')
            if j in [1, 6]:
                add(f'<rect x="{x-4}" y="14" width="40" height="91" fill="none" stroke="#55435b" stroke-width="2"/>')
        add('<circle cx="324" cy="83" r="5" fill="#fff9af"/><circle cx="9" cy="83" r="5" fill="#ff9c74"/></g>')
    add('</g>')
    for i in range(70):
        x, y = rng.randrange(1600), rng.randrange(763, 946)
        add(f'<path fill="#091d34" d="M{x} 910q-8 -80 -49 {y-910}q36 19 51 93l55-81-44 116Z"/>')
    add('</svg>')
    return "".join(s).encode()


def render(night, seconds):
    pix = Rsvg.Handle.new_from_data(landscape(night, seconds)).get_pixbuf()
    return pix.get_pixels()


def film(episode):
    night = episode == 2
    out = ROOT / "media/sea-train" / str(episode)
    for line in ("a", "b"):
        (out / line).mkdir(parents=True, exist_ok=True)
    ART.mkdir(parents=True, exist_ok=True)
    poster = ART / ("night.webp" if night else "sunset.webp")
    Image.frombytes("RGBA", (1280, 720), render(night, 12 if night else 6)).convert("RGB").save(poster, quality=94)
    with tempfile.TemporaryDirectory() as temp:
        movie = Path(temp) / "scene.mp4"
        # 两个不同音高的合成和弦，慢速起伏和淡入淡出。
        hz = 196 if night else 220
        chord = "+".join(f"sin(2*PI*{hz*k}*t)" for k in (1, 1.5, 2, 2.5))
        audio = f"aevalsrc=0.014*({chord})*(1-cos(PI*t/3)):s=44100:d={DURATION}"
        with subprocess.Popen([
            "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba",
            "-s", "1280x720", "-r", str(FPS), "-i", "-", "-f", "lavfi", "-i", audio,
            "-c:v", "libx264", "-threads", "3", "-preset", "veryfast", "-crf", "16",
            "-pix_fmt", "yuv420p", "-g", str(2*FPS), "-sc_threshold", "0",
            "-c:a", "aac", str(movie)
        ], stdin=subprocess.PIPE) as process:
            for frame in range(DURATION * FPS):
                process.stdin.write(render(night, frame/FPS))
            process.stdin.close()
            if process.wait():
                raise RuntimeError("视频编码失败")
        for line in ("a", "b"):
            video = ["-c:v", "copy"] if line == "a" else [
                "-vf", "scale=854:480", "-c:v", "libx264", "-threads", "3",
                "-preset", "fast", "-g", str(2*FPS), "-sc_threshold", "0"]
            # 在 tmux 中通过 timeout 运行时，后台进程读取控制终端会触发 SIGTTIN。
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(movie),
                            *video, "-c:a", "copy", "-hls_time", "2", "-hls_playlist_type", "vod",
                            "-hls_flags", "independent_segments", str(out / line / "index.m3u8")], check=True)
    print(f"第 {episode} 集已生成", flush=True)


if __name__ == "__main__":
    film(1)
    film(2)
