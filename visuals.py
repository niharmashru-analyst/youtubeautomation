"""Free visuals for each scene: Pexels / Pixabay stock (photos or video clips), Pollinations AI images,
and a generated gradient card as the last resort. No paid image API is ever called."""
import os
import time
import random
import hashlib
from pathlib import Path
from urllib.parse import quote

import requests
from PIL import Image, ImageDraw, ImageFilter

UA = {"User-Agent": "yt-auto-studio/1.0"}
TIMEOUT = 40
_last_pollinations = [0.0]


class NoResult(Exception):
    pass


def _orientation(ratio):
    return {"9:16": ("portrait", "vertical"), "16:9": ("landscape", "horizontal")}.get(ratio, ("square", "all"))


def _download(url, dest, max_mb=60):
    with requests.get(url, headers=UA, timeout=TIMEOUT, stream=True) as r:
        r.raise_for_status()
        size = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                size += len(chunk)
                if size > max_mb * 1024 * 1024:
                    raise NoResult("file too large")
                f.write(chunk)
    return dest


def _check_image(path):
    with Image.open(path) as im:
        im.verify()
    with Image.open(path) as im:
        if min(im.size) < 300:
            raise NoResult("image too small")
        if im.mode not in ("RGB", "L"):
            im.convert("RGB").save(path, "JPEG", quality=92)
    return path


# ---------------- providers ----------------
def pexels_photo(query, ratio, used):
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key:
        raise NoResult("no key")
    o, _ = _orientation(ratio)
    r = requests.get("https://api.pexels.com/v1/search", headers={"Authorization": key, **UA}, timeout=TIMEOUT,
                     params={"query": query, "orientation": o, "per_page": 15})
    r.raise_for_status()
    for p in r.json().get("photos", []):
        url = p["src"].get("large2x") or p["src"].get("original")
        if url and url not in used:
            return url, f"Pexels · {p.get('photographer', '')}"
    raise NoResult("no photo")


def pixabay_photo(query, ratio, used):
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        raise NoResult("no key")
    _, o = _orientation(ratio)
    r = requests.get("https://pixabay.com/api/", headers=UA, timeout=TIMEOUT,
                     params={"key": key, "q": query[:100], "image_type": "photo", "orientation": o,
                             "per_page": 20, "safesearch": "true"})
    r.raise_for_status()
    for h in r.json().get("hits", []):
        url = h.get("largeImageURL")
        if url and url not in used:
            return url, f"Pixabay · {h.get('user', '')}"
    raise NoResult("no photo")


def _pick_video_file(files, want_w, want_h):
    files = [f for f in files if f.get("link") or f.get("url")]
    need = min(want_w, want_h)
    good = [f for f in files if min(f.get("width") or 0, f.get("height") or 0) >= need * 0.9]
    pool = good or files
    pool.sort(key=lambda f: (f.get("width") or 0) * (f.get("height") or 0))
    return pool[0] if good else (pool[-1] if pool else None)


def pexels_video(query, ratio, used, size):
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key:
        raise NoResult("no key")
    o, _ = _orientation(ratio)
    r = requests.get("https://api.pexels.com/videos/search", headers={"Authorization": key, **UA}, timeout=TIMEOUT,
                     params={"query": query, "orientation": o, "per_page": 15, "size": "medium"})
    r.raise_for_status()
    for v in r.json().get("videos", []):
        f = _pick_video_file([x for x in v.get("video_files", []) if x.get("file_type") == "video/mp4"], *size)
        if f and f["link"] not in used:
            return f["link"], f"Pexels video · {v.get('user', {}).get('name', '')}"
    raise NoResult("no video")


def pixabay_video(query, ratio, used, size):
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        raise NoResult("no key")
    r = requests.get("https://pixabay.com/api/videos/", headers=UA, timeout=TIMEOUT,
                     params={"key": key, "q": query[:100], "per_page": 20, "safesearch": "true"})
    r.raise_for_status()
    want_portrait = ratio == "9:16"
    hits = r.json().get("hits", [])
    hits.sort(key=lambda h: 0 if ((h["videos"]["medium"].get("height", 0) > h["videos"]["medium"].get("width", 0)) == want_portrait) else 1)
    for h in hits:
        files = [dict(link=v.get("url"), width=v.get("width"), height=v.get("height")) for v in h.get("videos", {}).values()]
        f = _pick_video_file(files, *size)
        if f and f["link"] not in used:
            return f["link"], f"Pixabay video · {h.get('user', '')}"
    raise NoResult("no video")


def pollinations(prompt, ratio, size, seed):
    """Free AI image. Anonymous use is throttled (~1 image / 15 s) and may carry a small watermark;
    a free POLLINATIONS_API_KEY from enter.pollinations.ai removes those limits."""
    w, h = size
    key = os.environ.get("POLLINATIONS_API_KEY", "").strip()
    text = quote(prompt[:400], safe="")
    if key:
        url = f"https://gen.pollinations.ai/image/{text}?width={w}&height={h}&seed={seed}&nologo=true&model=flux&key={key}"
    else:
        wait = 16 - (time.time() - _last_pollinations[0])
        if wait > 0:
            time.sleep(wait)
        url = f"https://image.pollinations.ai/prompt/{text}?width={w}&height={h}&seed={seed}&nologo=true&model=flux"
    _last_pollinations[0] = time.time()
    return url, "Pollinations AI image"


def custom_video(prompt, size, seconds, dest):
    """Optional plug-in slot for your own AI video server (e.g. Wan2.2 on a 24GB+ GPU).
    Set CUSTOM_VIDEO_API_URL; the server receives JSON {prompt,width,height,seconds} and must return MP4 bytes."""
    url = os.environ.get("CUSTOM_VIDEO_API_URL", "").strip()
    if not url:
        raise NoResult("not configured")
    r = requests.post(url, json={"prompt": prompt, "width": size[0], "height": size[1], "seconds": round(seconds, 1)},
                      headers=UA, timeout=int(os.environ.get("CUSTOM_VIDEO_TIMEOUT", "1800")))
    r.raise_for_status()
    Path(dest).write_bytes(r.content)
    return dest


def gradient_card(dest, size, seed):
    rnd = random.Random(seed)
    w, h = size
    palettes = [((24, 18, 48), (139, 52, 255)), ((10, 30, 40), (0, 170, 160)), ((40, 12, 20), (240, 80, 60)),
                ((12, 20, 40), (60, 120, 255)), ((30, 24, 10), (240, 170, 40))]
    a, b = palettes[rnd.randrange(len(palettes))]
    im = Image.new("RGB", (w, h), a)
    d = ImageDraw.Draw(im)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=tuple(int(a[i] + (b[i] - a[i]) * t * 0.7) for i in range(3)))
    for _ in range(6):
        r = rnd.randint(min(w, h) // 6, min(w, h) // 2)
        x, y = rnd.randint(0, w), rnd.randint(0, h)
        d.ellipse((x - r, y - r, x + r, y + r), fill=tuple(min(255, c + 40) for c in b))
    im = im.filter(ImageFilter.GaussianBlur(min(w, h) // 8))
    im.save(dest, "JPEG", quality=90)
    return dest


# ---------------- main entry ----------------
def fetch_for_scene(scene, idx, folder, ratio, size, media_type, used, log=None, skip_first=0):
    """Fill scene['image'] (file name in folder), scene['kind'] (image|video) and scene['source']."""
    order = [s.strip() for s in os.environ.get("IMAGE_SOURCES", "pexels,pixabay,pollinations").split(",") if s.strip()]
    query = scene.get("search_query") or "abstract background"
    prompt = scene.get("image_prompt") or query
    seed = int(hashlib.md5(f"{prompt}{idx}{skip_first}".encode()).hexdigest()[:8], 16)
    attempts = []
    if os.environ.get("CUSTOM_VIDEO_API_URL", "").strip() and media_type in ("video", "ai"):
        try:
            dest = folder / f"scene_{idx:03d}_custom_{seed % 10000}.mp4"
            custom_video(prompt, size, scene["end"] - scene["start"], dest)
            scene.update(image=dest.name, kind="video", source="Custom AI video", source_url="")
            return scene
        except Exception as e:  # noqa: BLE001
            if log: log(f"Scene {idx + 1}: custom video server failed ({str(e)[:120]})")
    if media_type == "video":
        attempts += [("pexels-video", lambda: pexels_video(query, ratio, used, size)),
                     ("pixabay-video", lambda: pixabay_video(query, ratio, used, size))]
    table = {"pexels": lambda: pexels_photo(query, ratio, used),
             "pixabay": lambda: pixabay_photo(query, ratio, used),
             "pollinations": lambda: pollinations(prompt, ratio, size, seed)}
    if media_type == "ai":  # AI images first
        order = ["pollinations"] + [o for o in order if o != "pollinations"]
    attempts += [(name, table[name]) for name in order if name in table]

    for name, fn in attempts:
        try:
            url, credit = fn()
            is_video = name.endswith("video")
            dest = folder / f"scene_{idx:03d}_{hashlib.md5(url.encode()).hexdigest()[:6]}.{'mp4' if is_video else 'jpg'}"
            _download(url, dest)
            if not is_video:
                _check_image(dest)
            used.add(url)
            scene.update(image=dest.name, kind="video" if is_video else "image", source=credit, source_url=url)
            return scene
        except NoResult:
            continue
        except Exception as e:  # noqa: BLE001
            if log: log(f"Scene {idx + 1}: {name} failed ({str(e)[:120]})")
            continue
    dest = folder / f"scene_{idx:03d}_card.jpg"
    gradient_card(dest, size, seed)
    scene.update(image=dest.name, kind="image", source="Generated background", source_url="")
    if log: log(f"Scene {idx + 1}: no free image found for '{query}', used a gradient background")
    return scene
