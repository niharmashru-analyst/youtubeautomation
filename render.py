"""Video rendering with FFmpeg + Pillow: moving images / stock clips, timed captions, thumbnail."""
import os
import re
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter

ROOT = Path(__file__).resolve().parent
FONTS = ROOT / "fonts"
FPS = 30
SIZES = {
    ("9:16", "720"): (720, 1280), ("9:16", "1080"): (1080, 1920),
    ("16:9", "720"): (1280, 720), ("16:9", "1080"): (1920, 1080),
    ("1:1", "720"): (720, 720), ("1:1", "1080"): (1080, 1080),
}


class RenderError(RuntimeError):
    pass


def frame_size(options):
    return SIZES.get((options.get("ratio", "9:16"), str(options.get("quality", "720"))), (720, 1280))


def ffmpeg_exe():
    exe = os.environ.get("FFMPEG_PATH") or shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def run(cmd, timeout=3600):
    if cmd and cmd[0] == ffmpeg_exe() and "-nostdin" not in cmd:
        cmd = [cmd[0], "-nostdin", *cmd[1:]]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise RenderError("FFmpeg failed: " + (r.stderr or "")[-1500:])
    return r


def media_duration(path):
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", str(path)], capture_output=True,
                       text=True, errors="replace", timeout=120, stdin=subprocess.DEVNULL)
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", r.stderr or "")
    if not m:
        raise RenderError("Could not read the audio length. Is the file a valid audio file?")
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


# ---------------- text ----------------
def font_for(text, size):
    if re.search(r"[઀-૿]", text or ""):
        name = "NotoSansGujarati-Bold.ttf"
    elif re.search(r"[ऀ-ॿ]", text or ""):
        name = "NotoSansDevanagari-Bold.ttf"
    else:
        name = "NotoSans-Bold.ttf"
    try:
        return ImageFont.truetype(str(FONTS / name), size)
    except OSError:
        return ImageFont.load_default(size)


def wrap(draw, text, font, max_w):
    words, lines, line = text.split(), [], ""
    for w in words:
        test = (line + " " + w).strip()
        if not line or draw.textlength(test, font=font) <= max_w:
            line = test
        else:
            lines.append(line)
            line = w
    if line:
        lines.append(line)
    return lines


def caption_chunks(segments, max_chars):
    """Split subtitle segments into short on-screen chunks with proportional timing."""
    out = []
    for s in segments:
        words = s["text"].split()
        if not words:
            continue
        groups, cur = [], []
        for w in words:
            if cur and len(" ".join(cur + [w])) > max_chars:
                groups.append(cur)
                cur = []
            cur.append(w)
        if cur:
            groups.append(cur)
        total = sum(len(" ".join(g)) for g in groups)
        t = s["start"]
        span = max(0.3, s["end"] - s["start"])
        for g in groups:
            text = " ".join(g)
            d = span * len(text) / total
            out.append({"start": t, "end": t + d, "text": text})
            t += d
    return out


def caption_png(text, w, h, dest):
    vertical = h > w
    size = int((w if vertical else h) * (0.078 if vertical else 0.062))
    font = font_for(text, size)
    tmp = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    lines = wrap(tmp, text, font, int(w * 0.84))[:3]
    asc, desc = font.getmetrics()
    line_h = int((asc + desc) * 1.12)
    tw = int(max(tmp.textlength(l, font=font) for l in lines))
    pad_x, pad_y = int(size * 0.5), int(size * 0.3)
    bw, bh = tw + pad_x * 2, line_h * len(lines) + pad_y * 2
    im = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, bw - 1, bh - 1), radius=int(size * 0.35), fill=(0, 0, 0, 150))
    y = pad_y
    stroke = max(2, size // 14)
    for l in lines:
        lw = d.textlength(l, font=font)
        d.text(((bw - lw) / 2, y), l, font=font, fill=(255, 255, 255, 255), stroke_width=stroke, stroke_fill=(0, 0, 0, 255))
        y += line_h
    im.save(dest)
    x = (w - bw) // 2
    y = int(h * (0.70 if vertical else 0.80)) - bh // 2
    return x, max(0, min(y, h - bh - 10))


# ---------------- scenes ----------------
def cover(img, w, h):
    iw, ih = img.size
    k = max(w / iw, h / ih)
    img = img.resize((max(w, round(iw * k)), max(h, round(ih * k))), Image.LANCZOS)
    l, t = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((l, t, l + w, t + h))


MOTIONS = [
    ("(iw-ow)*t/{d}", "(ih-oh)/2"),          # pan right
    ("(iw-ow)*(1-t/{d})", "(ih-oh)/2"),      # pan left
    ("(iw-ow)/2", "(ih-oh)*t/{d}"),          # pan down
    ("(iw-ow)/2", "(ih-oh)*(1-t/{d})"),      # pan up
    ("(iw-ow)*t/{d}", "(ih-oh)*t/{d}"),      # diagonal
]


def render_scene(idx, scene, folder, w, h, captions, out, ffmpeg):
    start_f, end_f = round(scene["start"] * FPS), round(scene["end"] * FPS)
    frames = max(1, end_f - start_f)
    dur = frames / FPS
    src = folder / scene["image"]
    inputs, filters = [], []
    if scene.get("kind") == "video":
        inputs += ["-stream_loop", "-1", "-t", f"{dur + 0.5:.3f}", "-i", str(src)]
        filters.append(f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={FPS},setsar=1[bg]")
    else:
        zoom = 1.12
        prepared = folder / f"_prep_{idx:03d}.jpg"
        with Image.open(src) as im:
            cover(im.convert("RGB"), int(w * zoom) // 2 * 2, int(h * zoom) // 2 * 2).save(prepared, quality=92)
        mx, my = MOTIONS[idx % len(MOTIONS)]
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{dur + 0.5:.3f}", "-i", str(prepared)]
        filters.append(f"[0:v]crop={w}:{h}:x='{mx.format(d=max(dur, 0.1))}':y='{my.format(d=max(dur, 0.1))}',setsar=1[bg]")
    last = "bg"
    n = 1
    for c in captions:
        a, b = c["start"] - scene["start"], c["end"] - scene["start"]
        if b <= 0 or a >= dur:
            continue
        png = folder / f"_cap_{idx:03d}_{n:02d}.png"
        x, y = caption_png(c["text"], w, h, png)
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{dur + 0.5:.3f}", "-i", str(png)]
        filters.append(f"[{last}][{n}:v]overlay={x}:{y}:enable='between(t,{max(0, a):.3f},{b:.3f})'[v{n}]")
        last = f"v{n}"
        n += 1
    filters.append(f"[{last}]format=yuv420p[out]")
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *inputs,
           "-filter_complex", ";".join(filters), "-map", "[out]", "-frames:v", str(frames), "-an",
           "-c:v", "libx264", "-preset", os.environ.get("X264_PRESET") or ("ultrafast" if os.environ.get("RENDER") else "veryfast"), "-crf", "22",
           "-pix_fmt", "yuv420p", "-r", str(FPS), str(out)]
    run(cmd)


def render_video(folder, scenes, segments, audio, options, log=None, progress=None):
    folder = Path(folder)
    w, h = frame_size(options)
    ffmpeg = ffmpeg_exe()
    captions = caption_chunks(segments, 22 if h > w else 42) if options.get("captions", True) else []
    parts = []
    for i, sc in enumerate(scenes):
        part = folder / f"_part_{i:03d}.mp4"
        caps = [c for c in captions if c["end"] > sc["start"] and c["start"] < sc["end"]]
        render_scene(i, sc, folder, w, h, caps, part, ffmpeg)
        parts.append(part)
        if progress:
            progress(i + 1, len(scenes))
    lst = folder / "_parts.txt"
    lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts), encoding="utf-8")
    out = folder / "final_video.mp4"
    run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
         "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
         "-shortest", "-movflags", "+faststart", str(out)])
    for p in folder.glob("_*"):
        try:
            p.unlink()
        except OSError:
            pass
    if log:
        log(f"Video rendered ({w}x{h}, {len(scenes)} scenes)")
    return out


def make_thumbnail(folder, scenes, seo, title_fallback):
    folder = Path(folder)
    w, h = 1280, 720
    idx = seo.get("thumbnail_scene", 0) if scenes else 0
    idx = idx if 0 <= idx < len(scenes) else 0
    base = None
    if scenes:
        src = folder / scenes[idx]["image"]
        if scenes[idx].get("kind") == "video":
            frame = folder / "_thumbframe.jpg"
            try:
                run([ffmpeg_exe(), "-y", "-loglevel", "error", "-ss", "1", "-i", str(src), "-frames:v", "1", str(frame)])
                base = Image.open(frame).convert("RGB")
            except Exception:  # noqa: BLE001
                base = None
        elif src.exists():
            base = Image.open(src).convert("RGB")
    if base is None:
        base = Image.new("RGB", (w, h), (30, 20, 60))
    img = cover(base, w, h)
    shade = Image.new("L", (w, h))
    sd = ImageDraw.Draw(shade)
    for y in range(h):
        sd.line([(0, y), (w, y)], fill=int(40 + 170 * (y / h)))
    dark = Image.new("RGB", (w, h), (0, 0, 0))
    img = Image.composite(dark, img, shade.filter(ImageFilter.GaussianBlur(4)))
    text = (seo.get("thumbnail_text") or title_fallback or "").strip()
    if text:
        d = ImageDraw.Draw(img)
        size = 120
        while size > 50:
            font = font_for(text, size)
            lines = wrap(d, text, font, int(w * 0.9))
            if len(lines) <= 3:
                break
            size -= 8
        asc, desc = font.getmetrics()
        lh = int((asc + desc) * 1.05)
        y = h - 50 - lh * len(lines)
        for i, line in enumerate(lines):
            d.text((60, y), line, font=font, fill=(255, 221, 0) if i == 0 else (255, 255, 255),
                   stroke_width=max(4, size // 14), stroke_fill=(0, 0, 0))
            y += lh
    out = folder / "thumbnail.jpg"
    img.save(out, "JPEG", quality=90)
    for p in folder.glob("_thumbframe*"):
        p.unlink(missing_ok=True)
    return out


def write_srt(segments, dest):
    def ts(t):
        ms = int(round(t * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
    lines = []
    for i, s in enumerate(segments, 1):
        lines += [str(i), f"{ts(s['start'])} --> {ts(s['end'])}", s["text"], ""]
    Path(dest).write_text("\n".join(lines), encoding="utf-8")
    return dest
