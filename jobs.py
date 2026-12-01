"""Background worker: runs the whole pipeline without keeping the browser request open."""
import queue
import threading
import traceback
from pathlib import Path

import db
import ai
import visuals
import render
import youtube_api

_q = queue.Queue()
_started = False
_lock = threading.Lock()

LANG_CODE = {"devanagari": "hi", "roman": "hi", "gujarati": "gu", "english": "en"}


def enqueue(pid, action="full", **kw):
    db.update_project(pid, status="queued", step="Waiting in queue", error="")
    _q.put((pid, action, kw))
    start()


def start():
    global _started
    with _lock:
        if _started:
            return
        _started = True
        for pid in db.unfinished_projects():  # resume work interrupted by a restart
            _q.put((pid, "full", {}))
        threading.Thread(target=_worker, daemon=True, name="studio-worker").start()


def _worker():
    while True:
        pid, action, kw = _q.get()
        try:
            if action == "_callable":
                kw["fn"]()
            else:
                run(pid, action, **kw)
        except Exception as e:  # noqa: BLE001
            db.log(pid, "ERROR: " + str(e))
            db.log(pid, traceback.format_exc()[-1200:])
            db.update_project(pid, status="error", step="Failed – see log", error=str(e)[:800])
        finally:
            _q.task_done()


def _step(pid, text, progress):
    db.update_project(pid, status="working", step=text, progress=progress)
    db.log(pid, text)


def run(pid, action="full", feedback="", scene_ids=None):
    p = db.get_project(pid)
    if not p:
        return
    folder = db.PROJECTS / pid
    folder.mkdir(parents=True, exist_ok=True)
    opts = p["options"]
    log = lambda m: db.log(pid, m)  # noqa: E731
    audio = Path(p["audio_path"])

    # 1. duration + transcript
    duration = p.get("duration") or render.media_duration(audio)
    db.update_project(pid, duration=duration)
    segments = p.get("segments") or []
    if action == "full" and not segments:
        _step(pid, "Transcribing audio with Gemini", 8)
        segments = ai.transcribe(audio, duration, opts.get("script", "auto"), log=log)
        if not segments:
            raise RuntimeError("Gemini returned no speech. Is there talking in the audio?")
        db.update_project(pid, segments=segments, transcript="\n".join(s["text"] for s in segments))
        log(f"Transcript: {len(segments)} segments, {duration:.1f}s audio")

    # 2. scene plan + SEO
    scenes, seo = p.get("scenes") or [], p.get("seo") or {}
    if action == "replan" or (action == "full" and not scenes):
        _step(pid, "Planning scenes and writing SEO", 22)
        rules = [r["rule"] for r in db.list_rules(active_only=True)]
        scenes, new_seo = ai.plan(segments, duration, opts, rules, feedback=feedback, log=log)
        seo = new_seo if (action == "full" or not seo) else {**seo, **{k: v for k, v in new_seo.items() if v}}
        db.update_project(pid, scenes=scenes, seo=seo)
        log(f"Planned {len(scenes)} scenes")

    # 3. visuals
    size = render.frame_size(opts)
    used = {s.get("source_url") for s in scenes if s.get("source_url")}
    targets = [i for i, s in enumerate(scenes) if not s.get("image") or not (folder / s["image"]).exists()]
    if scene_ids:
        targets = sorted(set(targets) | set(scene_ids))
    if targets:
        for n, i in enumerate(targets):
            _step(pid, f"Finding free visuals ({n + 1}/{len(targets)})", 25 + int(30 * n / len(targets)))
            if scene_ids and i in scene_ids:
                scenes[i]["image"] = ""
            visuals.fetch_for_scene(scenes[i], i, folder, opts.get("ratio", "9:16"), size,
                                    opts.get("media", "photo"), used, log=log)
            db.update_project(pid, scenes=scenes)

    # 4. render
    _step(pid, "Rendering video", 58)
    video = render.render_video(folder, scenes, segments, audio, opts, log=log,
                                progress=lambda a, b: db.update_project(pid, step=f"Rendering scene {a}/{b}",
                                                                        progress=58 + int(32 * a / b)))
    thumb = render.make_thumbnail(folder, scenes, seo, seo.get("title") or p["name"])
    db.update_project(pid, video_path=str(video), thumb_path=str(thumb))

    # 5. upload (optional)
    if opts.get("auto_upload") and action == "full" and not p.get("youtube_id"):
        upload(pid)
    else:
        db.update_project(pid, status="review", step="Ready – review and upload", progress=100)


def upload(pid, overrides=None):
    p = db.get_project(pid)
    opts, seo = p["options"], dict(p.get("seo") or {})
    seo.update({k: v for k, v in (overrides or {}).items() if v is not None})
    _step(pid, "Uploading to YouTube", 92)
    description = seo.get("description", "")
    tags_line = " ".join(seo.get("hashtags") or [])
    if tags_line and tags_line not in description:
        description = (description + "\n\n" + tags_line).strip()
    credits = sorted({s.get("source", "") for s in p.get("scenes") or [] if s.get("source", "").startswith(("Pexels", "Pixabay"))})
    if credits:
        description += "\n\nVisuals: " + ", ".join(credits)[:600]
    used_ai = any(("Pollinations" in (s.get("source") or "")) or ("Custom AI" in (s.get("source") or "")) for s in p.get("scenes") or [])
    shorts = opts.get("ratio") == "9:16" and (p.get("duration") or 0) <= 180
    vid, thumb_ok = youtube_api.upload(
        p["video_path"], p.get("thumb_path"), seo.get("title") or p["name"], description, seo.get("tags") or [],
        privacy=opts.get("privacy", "private"), category=opts.get("category", "22"), shorts=shorts,
        ai_content=used_ai or bool(opts.get("ai_label")), language=LANG_CODE.get(opts.get("script")),
        publish_at=opts.get("publish_at") or None, log=lambda m: db.log(pid, m))
    db.update_project(pid, youtube_id=vid, status="uploaded", step="Uploaded to YouTube", progress=100, seo=seo)
    db.log(pid, f"Uploaded: https://www.youtube.com/watch?v={vid} (thumbnail set: {thumb_ok})")
    return vid


def enqueue_upload(pid, overrides):
    def job():
        try:
            upload(pid, overrides)
        except Exception as e:  # noqa: BLE001
            db.log(pid, "Upload error: " + str(e))
            db.update_project(pid, status="review", step="Upload failed – see log", error=str(e)[:800])
    _q.put((pid, "_callable", {"fn": job}))
    start()
