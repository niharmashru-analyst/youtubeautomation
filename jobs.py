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
import google_drive

_q = queue.Queue()
_started = False
_lock = threading.Lock()
_thread = None
_current = {"pid": None, "since": None}

LANG_CODE = {"devanagari": "hi", "roman": "hi", "gujarati": "gu", "english": "en"}


def enqueue(pid, action="full", **kw):
    db.update_project(pid, status="queued", step="Waiting in queue", error="")
    _q.put((pid, action, kw))
    start()


def start():
    """Start the background worker (and restart it if it ever died)."""
    global _started, _thread
    with _lock:
        if not _started:
            _started = True
            for pid in db.unfinished_projects():  # resume work interrupted by a restart
                _q.put((pid, "full", {}))
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_worker, daemon=True, name="studio-worker")
            _thread.start()


def health():
    import time
    return {"worker_alive": bool(_thread and _thread.is_alive()), "queue_size": _q.qsize(),
            "working_on": _current["pid"],
            "working_for_s": int(time.time() - _current["since"]) if _current["since"] else 0}


def _worker():
    import time
    while True:
        try:
            pid, action, kw = _q.get()
        except Exception:  # noqa: BLE001
            continue
        _current.update(pid=pid, since=time.time())
        try:
            if action == "_callable":
                kw["fn"]()
            else:
                db.log(pid, "Job started")
                run(pid, action, **kw)
        except BaseException as e:  # noqa: BLE001 – never let the worker die
            try:
                db.log(pid, "ERROR: " + str(e))
                db.log(pid, traceback.format_exc()[-1200:])
                db.update_project(pid, status="error", step="Failed – see log", error=str(e)[:800])
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        finally:
            _current.update(pid=None, since=None)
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
    if not p.get("duration"):
        _step(pid, "Reading audio", 3)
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

    render.write_srt(segments, folder / "captions.srt")

    # 5. upload (optional)
    dest = opts.get("destination", "drive")
    if action == "full" and dest == "drive" and not p.get("drive_url") and google_drive.connected():
        upload_drive(pid)
    elif action == "full" and dest == "youtube" and not p.get("youtube_id") and youtube_api.connected():
        upload(pid)
    else:
        db.update_project(pid, status="review", step="Ready – review, download or upload", progress=100)


def _description(p, seo):
    description = seo.get("description", "")
    tags_line = " ".join(seo.get("hashtags") or [])
    if tags_line and tags_line not in description:
        description = (description + "\n\n" + tags_line).strip()
    skip = ("Pollinations", "Generated", "Your upload", "Custom AI")
    credits = sorted({s.get("source", "") for s in p.get("scenes") or [] if s.get("source") and not s["source"].startswith(skip)})
    if credits:
        block = "\n\nVisual credits:\n" + "\n".join(credits)
        description = (description[:max(0, 4800 - len(block))] + block)[:4900]
    return description


def upload_drive(pid):
    p = db.get_project(pid)
    seo = p.get("seo") or {}
    folder = db.PROJECTS / pid
    _step(pid, "Uploading to Google Drive", 92)
    used_ai = any(("Pollinations" in (s.get("source") or "")) or ("Custom AI" in (s.get("source") or "")) for s in p.get("scenes") or [])
    details = folder / "youtube_details.txt"
    details.write_text(
        "TITLE\n" + (seo.get("title") or p["name"]) + "\n\n"
        + ("OTHER TITLE IDEAS\n" + "\n".join(seo.get("title_options") or []) + "\n\n" if seo.get("title_options") else "")
        + "DESCRIPTION\n" + _description(p, seo) + "\n\n"
        + "TAGS (paste in YouTube Studio → Show more → Tags)\n" + ", ".join(seo.get("tags") or []) + "\n\n"
        + "THUMBNAIL TEXT\n" + (seo.get("thumbnail_text") or "") + "\n\n"
        + ("NOTE: uses AI-generated images – in YouTube Studio answer YES to 'Altered or synthetic content'.\n" if used_ai else ""),
        encoding="utf-8")
    name = (seo.get("title") or p["name"])[:90]
    link = google_drive.upload_project([
        (folder / "final_video.mp4", "video/mp4"), (folder / "thumbnail.jpg", "image/jpeg"),
        (details, "text/plain"), (folder / "captions.srt", "application/x-subrip"),
    ], f"{p['created_at'][:10]} – {name}", log=lambda m: db.log(pid, m))
    db.update_project(pid, drive_url=link, status="uploaded", step="Saved to Google Drive", progress=100)
    db.log(pid, f"Google Drive folder: {link}")
    return link


def upload(pid, overrides=None):
    p = db.get_project(pid)
    opts, seo = p["options"], dict(p.get("seo") or {})
    seo.update({k: v for k, v in (overrides or {}).items() if v is not None})
    _step(pid, "Uploading to YouTube", 92)
    description = _description(p, seo)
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


def enqueue_upload(pid, overrides, target="youtube"):
    def job():
        try:
            upload_drive(pid) if target == "drive" else upload(pid, overrides)
        except Exception as e:  # noqa: BLE001
            db.log(pid, "Upload error: " + str(e))
            db.update_project(pid, status="review", step="Upload failed – see log", error=str(e)[:800])
    _q.put((pid, "_callable", {"fn": job}))
    start()
