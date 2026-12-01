"""Gemini calls: timed transcription, scene planning and SEO. Free-tier friendly: 2 calls per video."""
import os
import json
import math
import time
import re

DEFAULT_MODELS = ["gemini-flash-latest", "gemini-2.5-flash", "gemini-2.5-flash-lite"]
INLINE_LIMIT = 14 * 1024 * 1024  # bigger files go through the Files API

MIME = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".aac": "audio/aac",
        ".ogg": "audio/ogg", ".flac": "audio/flac", ".mp4": "audio/mp4", ".webm": "audio/webm",
        ".opus": "audio/ogg"}


class AIError(RuntimeError):
    pass


def _client():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise AIError("GEMINI_API_KEY is missing. Add it in your .env file (or Render Environment).")
    from google import genai
    return genai.Client(api_key=key)


def _models():
    chosen = os.environ.get("GEMINI_MODEL", "").strip()
    models = [chosen] if chosen else []
    return models + [m for m in DEFAULT_MODELS if m not in models]


def _generate(contents, want_json=True, log=None):
    """Try each free model; retry rate limits with backoff. Never switches to a paid provider."""
    from google.genai import types
    client = _client()
    cfg = types.GenerateContentConfig(response_mime_type="application/json", temperature=0.4) if want_json else None
    last = None
    for model in _models():
        for attempt in range(4):
            try:
                r = client.models.generate_content(model=model, contents=contents, config=cfg)
                text = (r.text or "").strip()
                if not text:
                    raise AIError("Gemini returned an empty answer.")
                return _parse_json(text) if want_json else text
            except Exception as e:  # noqa: BLE001
                last = e
                msg = str(e)
                if "404" in msg or "not found" in msg.lower() or "not supported" in msg.lower():
                    if log: log(f"Model {model} unavailable, trying next free model")
                    break
                if any(x in msg for x in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE", "500", "overloaded")):
                    if "PerDay" in msg or "per day" in msg.lower():
                        if log: log(f"Daily free quota used up on {model}, trying next free model")
                        break
                    wait = 20 * (attempt + 1)
                    if log: log(f"Gemini busy/rate-limited, retrying in {wait}s")
                    time.sleep(wait)
                    continue
                if isinstance(e, (json.JSONDecodeError, AIError)) and attempt < 1:
                    continue
                raise AIError(f"Gemini error: {msg[:600]}")
    raise AIError(f"Gemini failed on all free models: {str(last)[:600]}")


def _parse_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = min([i for i in (text.find("{"), text.find("[")) if i >= 0] or [0])
        end = max(text.rfind("}"), text.rfind("]"))
        return json.loads(text[start:end + 1])


def _audio_part(path, log=None):
    from google.genai import types
    mime = MIME.get(path.suffix.lower(), "audio/mpeg")
    size = path.stat().st_size
    if size <= INLINE_LIMIT:
        return types.Part.from_bytes(data=path.read_bytes(), mime_type=mime)
    if log: log(f"Large audio ({size // 1024 // 1024} MB): uploading through Gemini Files API")
    client = _client()
    f = client.files.upload(file=str(path), config={"mime_type": mime})
    for _ in range(60):
        state = getattr(getattr(f, "state", None), "name", "ACTIVE")
        if state == "ACTIVE":
            return f
        if state == "FAILED":
            raise AIError("Gemini could not process this audio file.")
        time.sleep(3)
        f = client.files.get(name=f.name)
    raise AIError("Timed out waiting for Gemini to process the audio.")


SCRIPT_HINT = {
    "devanagari": "Write Hindi words in Devanagari script (हिंदी). Keep English words that the speaker says in English as English (Latin letters).",
    "roman": "Write everything in Roman/Latin letters (Hinglish style, e.g. 'aaj hum baat karenge').",
    "gujarati": "Write Gujarati words in Gujarati script (ગુજરાતી). Keep English words in English.",
    "english": "Translate and write the text in natural English.",
    "auto": "Write in the script that is normal for the spoken language.",
}


def transcribe(audio_path, duration, script, log=None):
    prompt = f"""Transcribe this audio accurately with timestamps.
The audio is {duration:.1f} seconds long.
{SCRIPT_HINT.get(script, SCRIPT_HINT['auto'])}
Split into short subtitle segments of roughly 1.5 to 4 seconds (max ~10 words each), following natural pauses.
Return JSON exactly like:
{{"language": "hi", "segments": [{{"start": 0.0, "end": 2.4, "text": "..."}}]}}
start/end are seconds from the beginning (numbers, not strings). Segments must be in order, not overlap,
and cover all speech up to the end of the audio. Do not invent words. Do not add notes."""
    data = _generate([prompt, _audio_part(audio_path, log)], log=log)
    segs = data.get("segments") if isinstance(data, dict) else data
    return normalize_segments(segs or [], duration)


def _sec(v):
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if ":" in s:  # "MM:SS" or "HH:MM:SS(.ms)"
        parts = [float(x) for x in s.split(":")]
        total = 0.0
        for p in parts:
            total = total * 60 + p
        return total
    try:
        return float(s)
    except ValueError:
        return 0.0


def normalize_segments(raw, duration):
    segs = []
    for s in raw:
        if not isinstance(s, dict):
            continue
        text = str(s.get("text", "")).strip()
        if not text:
            continue
        segs.append({"start": _sec(s.get("start", 0)), "end": _sec(s.get("end", 0)), "text": text})
    if not segs:
        return []
    segs.sort(key=lambda s: s["start"])
    last_end = max(s["end"] for s in segs)
    # If Gemini's clock is clearly off, stretch/shrink timings to the real duration.
    if duration and (last_end > duration * 1.08 or last_end < duration * 0.6 or last_end <= 0):
        if last_end <= 0:
            return distribute_by_length([s["text"] for s in segs], duration)
        k = duration / last_end
        for s in segs:
            s["start"] *= k
            s["end"] *= k
    for i, s in enumerate(segs):
        s["start"] = max(0.0, min(s["start"], duration))
        nxt = segs[i + 1]["start"] if i + 1 < len(segs) else duration
        if s["end"] <= s["start"]:
            s["end"] = s["start"] + 2.5
        s["end"] = min(s["end"], duration)
        if nxt > s["start"]:
            s["end"] = min(s["end"], nxt)
        s["end"] = max(s["end"], s["start"] + 0.4)
        s["start"], s["end"] = round(s["start"], 2), round(s["end"], 2)
    return segs


def distribute_by_length(texts, duration):
    total = sum(max(1, len(t)) for t in texts)
    t, out = 0.0, []
    for text in texts:
        d = duration * max(1, len(text)) / total
        out.append({"start": round(t, 2), "end": round(t + d, 2), "text": text})
        t += d
    return out


def plan(segments, duration, options, rules, feedback="", log=None):
    vertical = options.get("ratio") == "9:16"
    target = 4.0 if vertical or duration <= 90 else 7.0
    n = max(1, min(60, math.ceil(duration / target)))
    rules_text = "\n".join("- " + r for r in rules) or "- (none yet)"
    timed = "\n".join(f"[{s['start']:.1f}-{s['end']:.1f}] {s['text']}" for s in segments)
    prompt = f"""You are a YouTube video editor making a faceless {options.get('platform', 'YouTube Shorts')} video.
Visual style: {options.get('style', 'Cinematic')}. Total length: {duration:.1f}s. Aspect ratio {options.get('ratio')}.
Plan about {n} visual scenes (each ~{target:.0f}s) that together cover 0 to {duration:.1f} seconds with no gaps.
Each scene must show something concrete that matches what is being said at that moment.

For every scene give:
- "start", "end": seconds (numbers)
- "search_query": 2-4 simple ENGLISH words for a stock-photo search (concrete nouns, e.g. "farmer wheat field", "stock market chart"). No names of private people.
- "image_prompt": one ENGLISH sentence describing a photo-realistic image for an AI image generator, no text/letters/logos in the image.

Also write SEO for the video in the same language/script as the narration (title may mix English keywords):
- "title": max 90 characters, catchy but honest, no clickbait lies
- "title_options": 4 alternatives
- "description": 3 short paragraphs + a line of hashtags
- "tags": up to 15 search tags
- "hashtags": 3-5 hashtags starting with #
- "thumbnail_text": 2-5 punchy words for the thumbnail
- "thumbnail_scene": index (0-based) of the scene whose image best fits the thumbnail

Creator rules (always follow):
{rules_text}
{('Extra correction for THIS video (apply it): ' + feedback) if feedback else ''}

Return JSON: {{"scenes": [...], "seo": {{...}}}}

TIMED NARRATION:
{timed[:30000]}"""
    data = _generate(prompt, log=log)
    scenes = normalize_scenes(data.get("scenes", []) if isinstance(data, dict) else [], duration, segments, target)
    seo = data.get("seo", {}) if isinstance(data, dict) else {}
    return scenes, clean_seo(seo, segments)


def normalize_scenes(raw, duration, segments, target):
    scenes = []
    for s in raw or []:
        if not isinstance(s, dict):
            continue
        scenes.append({"start": _sec(s.get("start", 0)), "end": _sec(s.get("end", 0)),
                       "search_query": str(s.get("search_query", "")).strip()[:80] or "abstract background",
                       "image_prompt": str(s.get("image_prompt", "")).strip()[:500]})
    scenes = [s for s in scenes if s["end"] > s["start"]]
    scenes.sort(key=lambda s: s["start"])
    if not scenes:  # fallback: even split
        n = max(1, math.ceil(duration / target))
        scenes = [{"start": i * duration / n, "end": (i + 1) * duration / n,
                   "search_query": "cinematic abstract background", "image_prompt": "cinematic abstract background"}
                  for i in range(n)]
    # make scenes contiguous from 0 to duration
    scenes[0]["start"] = 0.0
    for i in range(len(scenes) - 1):
        boundary = scenes[i + 1]["start"]
        if boundary <= scenes[i]["start"] + 0.5:
            boundary = scenes[i]["start"] + 0.5
        scenes[i]["end"] = boundary
        scenes[i + 1]["start"] = boundary
    scenes[-1]["end"] = duration
    scenes = [s for s in scenes if s["end"] - s["start"] >= 0.3] or scenes[:1]
    scenes[-1]["end"] = duration
    for i, s in enumerate(scenes):
        s["start"], s["end"] = round(s["start"], 2), round(s["end"], 2)
        s.setdefault("image", "")
        s.setdefault("source", "")
        s["id"] = i
    return scenes


def clean_seo(seo, segments):
    if not isinstance(seo, dict):
        seo = {}
    first = segments[0]["text"] if segments else "New video"
    out = {
        "title": str(seo.get("title") or first)[:100],
        "title_options": [str(t)[:100] for t in (seo.get("title_options") or [])][:6],
        "description": str(seo.get("description") or "")[:4900],
        "tags": [str(t).strip()[:60] for t in (seo.get("tags") or []) if str(t).strip()][:20],
        "hashtags": [("#" + str(h).lstrip("#").replace(" ", ""))[:40] for h in (seo.get("hashtags") or []) if str(h).strip()][:6],
        "thumbnail_text": str(seo.get("thumbnail_text") or "")[:60],
        "thumbnail_scene": int(seo.get("thumbnail_scene") or 0) if str(seo.get("thumbnail_scene", "0")).isdigit() else 0,
    }
    return out
