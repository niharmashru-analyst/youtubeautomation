"""Free visuals for each scene: Pexels / Pixabay stock (photos or video clips), Pollinations AI images,
and a generated gradient card as the last resort. No paid image API is ever called."""
import os
import time
import random
import hashlib
import re
from pathlib import Path
from urllib.parse import quote

import requests
from PIL import Image, ImageDraw, ImageFilter

UA = {"User-Agent": "YTAutoStudio/1.1 (personal YouTube video tool; python-requests)"}
OK_LICENSES = ("cc0", "public domain", "pdm", "cc by", "cc-by", "cc by-sa", "cc-by-sa", "attribution")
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


def unsplash_photo(query, ratio, used):
    """Free key from unsplash.com/developers (demo: 50 searches/hour)."""
    key = os.environ.get("UNSPLASH_ACCESS_KEY", "").strip()
    if not key:
        raise NoResult("no key")
    o = {"9:16": "portrait", "16:9": "landscape"}.get(ratio, "squarish")
    h = {"Authorization": f"Client-ID {key}", **UA}
    r = requests.get("https://api.unsplash.com/search/photos", headers=h, timeout=TIMEOUT,
                     params={"query": query, "orientation": o, "per_page": 15, "content_filter": "high"})
    r.raise_for_status()
    for p in r.json().get("results", []):
        url = p["urls"]["raw"] + "&w=2000&q=85&fm=jpg"
        if p["urls"]["raw"] in used or url in used:
            continue
        try:  # Unsplash asks apps to report downloads
            requests.get(p["links"]["download_location"], headers=h, timeout=15)
        except Exception:  # noqa: BLE001
            pass
        return url, f"Photo by {p.get('user', {}).get('name', '')} on Unsplash"
    raise NoResult("no photo")


def openverse_photo(query, ratio, used):
    """Openly licensed images, no key needed (anonymous use is rate-limited)."""
    ar = {"9:16": "tall", "16:9": "wide"}.get(ratio, "square")
    params = {"q": query, "license_type": "commercial,modification", "page_size": 20, "mature": "false"}
    r = requests.get("https://api.openverse.org/v1/images/", headers=UA, timeout=TIMEOUT,
                     params={**params, "aspect_ratio": ar, "size": "large"})
    r.raise_for_status()
    results = r.json().get("results", [])
    if not results:  # retry without shape/size filters
        r = requests.get("https://api.openverse.org/v1/images/", headers=UA, timeout=TIMEOUT, params=params)
        r.raise_for_status()
        results = r.json().get("results", [])
    for it in results:
        url = it.get("url")
        if not url or url in used or min(it.get("width") or 999, it.get("height") or 999) < 500:
            continue
        lic = f"{(it.get('license') or '').upper()} {it.get('license_version') or ''}".strip()
        return url, f"{it.get('creator') or 'Unknown'} ({'CC ' + lic if lic and not lic.startswith(('CC0', 'PDM')) else lic}) via Openverse – {it.get('foreign_landing_url', '')}"
    raise NoResult("no photo")


def wikimedia_photo(query, ratio, used):
    """Wikimedia Commons, no key needed. Only free licences (PD / CC0 / CC BY / CC BY-SA) are used."""
    r = requests.get("https://commons.wikimedia.org/w/api.php", headers=UA, timeout=TIMEOUT, params={
        "action": "query", "format": "json", "generator": "search", "gsrsearch": f"filetype:bitmap {query}",
        "gsrnamespace": 6, "gsrlimit": 20, "prop": "imageinfo", "iiprop": "url|size|extmetadata",
        "iiurlwidth": 1920})
    r.raise_for_status()
    pages = sorted(r.json().get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
    want_tall = ratio == "9:16"
    pages.sort(key=lambda p: 0 if ((p.get("imageinfo") or [{}])[0].get("height", 0) > (p.get("imageinfo") or [{}])[0].get("width", 1)) == want_tall else 1)
    for p in pages:
        info = (p.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata", {})
        lic = (meta.get("LicenseShortName", {}).get("value") or "").strip()
        url = info.get("thumburl") or info.get("url")
        if not url or url in used or min(info.get("width", 0), info.get("height", 0)) < 600:
            continue
        if not lic or not any(x in lic.lower() for x in OK_LICENSES) or re.search(r"\b(nc|nd)\b", lic.lower()):
            continue
        artist = re.sub(r"<[^>]+>", "", meta.get("Artist", {}).get("value") or "Unknown").strip()[:80]
        return url, f"{artist} ({lic}) via Wikimedia Commons – {info.get('descriptionurl', '')}"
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
    order = [s.strip() for s in os.environ.get(
        "IMAGE_SOURCES", "unsplash,pexels,pixabay,openverse,wikimedia,pollinations").split(",") if s.strip()]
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
    table = {"unsplash": lambda: unsplash_photo(query, ratio, used),
             "openverse": lambda: openverse_photo(query, ratio, used),
             "wikimedia": lambda: wikimedia_photo(query, ratio, used),
             "pexels": lambda: pexels_photo(query, ratio, used),
             "pixabay": lambda: pixabay_photo(query, ratio, used),
             "pollinations": lambda: pollinations(prompt, ratio, size, seed)}
    if media_type == "ai":  # AI images first, stock photos only as backup
        order = ["pollinations"] + [o for o in order if o != "pollinations"]
    else:  # photos / videos: AI image is the last resort before a plain background
        order = [o for o in order if o != "pollinations"] + (["pollinations"] if "pollinations" in order else [])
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
