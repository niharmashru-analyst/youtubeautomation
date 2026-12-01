"""YT Auto Studio – audio in, finished YouTube video out. Free-tier first."""
import os
import uuid
import hmac
from pathlib import Path
from datetime import datetime

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:
    pass

from flask import (Flask, render_template, request, redirect, url_for, flash, send_from_directory,
                   session, jsonify, abort, Response)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

import db
import jobs
import youtube_api
import google_drive

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)  # correct https:// behind Render etc.
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or "dev-only-" + str(db.DB_PATH)
app.config.update(MAX_CONTENT_LENGTH=int(os.environ.get("MAX_UPLOAD_MB", "200")) * 1024 * 1024,
                  SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True)

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus", ".webm", ".mp4"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm"}
HOSTED = bool(os.environ.get("RENDER") or os.environ.get("HOSTED"))
CATEGORIES = [("22", "People & Blogs"), ("27", "Education"), ("24", "Entertainment"), ("25", "News & Politics"),
              ("26", "Howto & Style"), ("28", "Science & Technology"), ("17", "Sports"), ("10", "Music"),
              ("23", "Comedy"), ("19", "Travel & Events"), ("20", "Gaming"), ("29", "Nonprofits & Activism")]

db.init()
jobs.start()


# ---------------- login ----------------
def password():
    return os.environ.get("APP_PASSWORD", "").strip()


@app.before_request
def require_login():
    if request.endpoint in ("login", "health", "static"):
        return
    if not password():
        if HOSTED:
            return Response("Set APP_PASSWORD in your hosting Environment before using this app online.", 503)
        return  # local use on your own PC: no password needed
    if not session.get("ok"):
        return redirect(url_for("login", next=request.path))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if password() and hmac.compare_digest(request.form.get("password", ""), password()):
            session.permanent = True
            session["ok"] = True
            nxt = request.args.get("next", "/")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/")
        flash("Wrong password.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.context_processor
def globals_():
    return {"yt_connected": youtube_api.connected(), "drive_connected": google_drive.connected(),
            "has_password": bool(password())}


# ---------------- home ----------------
@app.route("/")
def index():
    return render_template("index.html", projects=db.list_projects(), rules=db.list_rules(),
                           categories=CATEGORIES, hosted=HOSTED, keys=key_status())


def key_status():
    return {"gemini": bool(os.environ.get("GEMINI_API_KEY")), "pexels": bool(os.environ.get("PEXELS_API_KEY")),
            "pixabay": bool(os.environ.get("PIXABAY_API_KEY")),
            "unsplash": bool(os.environ.get("UNSPLASH_ACCESS_KEY")),
            "google_client": bool(youtube_api.client_id() and youtube_api.client_secret()),
            "pollinations_key": bool(os.environ.get("POLLINATIONS_API_KEY")),
            "custom_video": bool(os.environ.get("CUSTOM_VIDEO_API_URL"))}


def to_rfc3339(local_value):
    if not local_value:
        return None
    try:
        dt = datetime.strptime(local_value, "%Y-%m-%dT%H:%M")
    except ValueError:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:00") + os.environ.get("APP_UTC_OFFSET", "+05:30")


@app.post("/create")
def create():
    files = [f for f in request.files.getlist("audio") if f and f.filename]
    good = [f for f in files if Path(f.filename).suffix.lower() in AUDIO_EXTS]
    if not good:
        flash("Upload at least one audio file (MP3, WAV, M4A, AAC, OGG, FLAC, OPUS).", "error")
        return redirect(url_for("index"))
    form = request.form
    privacy = form.get("privacy", "private")
    opts = {
        "ratio": form.get("ratio", "9:16") if form.get("ratio") in ("9:16", "16:9", "1:1") else "9:16",
        "quality": form.get("quality", "720") if form.get("quality") in ("720", "1080") else "720",
        "script": form.get("script", "devanagari"),
        "platform": form.get("platform", "YouTube Shorts"),
        "style": form.get("style", "Cinematic, realistic"),
        "media": form.get("media", "ai") if form.get("media") in ("video", "photo", "ai") else "ai",
        "captions": form.get("captions") == "on",
        "destination": form.get("destination", "drive") if form.get("destination") in ("drive", "youtube", "none") else "drive",
        "privacy": privacy if privacy in ("private", "unlisted", "public") else "private",
        "category": form.get("category", "22"),
        "ai_label": form.get("ai_label") == "on",
        "publish_at": to_rfc3339(form.get("publish_at")),
    }
    if opts["publish_at"]:
        opts["privacy"] = "private"  # YouTube requires private for scheduled publishing
    for f in good:
        pid = uuid.uuid4().hex[:10]
        folder = db.PROJECTS / pid
        folder.mkdir(parents=True, exist_ok=True)
        safe = secure_filename(f.filename) or "audio.mp3"
        audio = folder / ("source_audio" + Path(safe).suffix.lower())
        f.save(audio)
        name = Path(f.filename).stem[:80] or "New video"
        db.create_project(pid, name, opts, audio)
        jobs.enqueue(pid, "full")
    flash(f"{len(good)} video(s) started. You can close this page – work continues in the background.", "success")
    if len(good) == 1:
        return redirect(url_for("project", pid=pid))
    return redirect(url_for("index"))


# ---------------- project ----------------
def need(pid):
    p = db.get_project(pid)
    if not p:
        abort(404)
    return p


@app.route("/project/<pid>")
def project(pid):
    p = need(pid)
    return render_template("project.html", p=p, seo=p.get("seo") or {}, categories=CATEGORIES)


@app.route("/project/<pid>/status")
def status(pid):
    jobs.start()  # revives the background worker if it stopped
    p = need(pid)
    return jsonify({k: p.get(k) for k in ("status", "step", "progress", "youtube_id", "error")} |
                   {"log": (p.get("log") or "")[-6000:]})


@app.route("/project/<pid>/file/<path:name>")
def project_file(pid, name):
    need(pid)
    folder = (db.PROJECTS / pid).resolve()
    path = (folder / name).resolve()
    if folder not in path.parents or not path.is_file():
        abort(404)
    return send_from_directory(folder, name, as_attachment=request.args.get("download") == "1")


def busy(p):
    if p["status"] in ("queued", "working"):
        flash("Please wait – this video is still being processed.", "error")
        return True
    return False


@app.post("/project/<pid>/seo")
def save_seo(pid):
    p = need(pid)
    seo = dict(p.get("seo") or {})
    seo["title"] = request.form.get("title", "")[:100]
    seo["description"] = request.form.get("description", "")[:4900]
    seo["tags"] = [t.strip() for t in request.form.get("tags", "").split(",") if t.strip()][:30]
    seo["hashtags"] = [("#" + h.lstrip("#")) for h in request.form.get("hashtags", "").split() if h.strip("#")][:8]
    opts = dict(p["options"])
    if request.form.get("privacy") in ("private", "unlisted", "public"):
        opts["privacy"] = request.form["privacy"]
    opts["category"] = request.form.get("category", opts.get("category", "22"))
    opts["publish_at"] = to_rfc3339(request.form.get("publish_at")) if request.form.get("publish_at") else None
    if opts["publish_at"]:
        opts["privacy"] = "private"
    db.update_project(pid, seo=seo, options=opts)
    if request.form.get("do") == "drive":
        if not p.get("video_path"):
            flash("The video is not ready yet.", "error")
        elif not google_drive.connected():
            flash("Connect Google Drive in Settings first (one time only).", "error")
        else:
            jobs.enqueue_upload(pid, {}, target="drive")
            db.update_project(pid, status="working", step="Uploading to Google Drive")
            flash("Saving to Google Drive…", "success")
    elif request.form.get("do") == "upload":
        if not p.get("video_path"):
            flash("The video is not ready yet.", "error")
        elif p.get("youtube_id"):
            flash("Already uploaded. Delete it on YouTube first if you want to re-upload.", "error")
        elif not youtube_api.connected():
            flash("Connect YouTube in Settings first (one time only).", "error")
        else:
            jobs.enqueue_upload(pid, {})
            db.update_project(pid, status="working", step="Uploading to YouTube")
            flash("Upload started.", "success")
    else:
        flash("Saved.", "success")
    return redirect(url_for("project", pid=pid))


@app.post("/project/<pid>/scenes")
def edit_scenes(pid):
    p = need(pid)
    if busy(p):
        return redirect(url_for("project", pid=pid))
    scenes = p.get("scenes") or []
    refetch = []
    folder = db.PROJECTS / pid
    for i, s in enumerate(scenes):
        q = request.form.get(f"q{i}", "").strip()
        if q and q != s.get("search_query"):
            s["search_query"] = q
            s["image_prompt"] = q
            refetch.append(i)
        if request.form.get(f"new{i}") == "on" and i not in refetch:
            refetch.append(i)
        up = request.files.get(f"file{i}")
        if up and up.filename:
            ext = Path(up.filename).suffix.lower()
            if ext in IMAGE_EXTS | VIDEO_EXTS:
                name = f"scene_{i:03d}_own_{uuid.uuid4().hex[:5]}{ext if ext != '.jpeg' else '.jpg'}"
                up.save(folder / name)
                s.update(image=name, kind="video" if ext in VIDEO_EXTS else "image", source="Your upload", source_url="")
                if i in refetch:
                    refetch.remove(i)
    db.update_project(pid, scenes=scenes)
    jobs.enqueue(pid, "visuals", scene_ids=refetch)
    flash("Updating scenes and re-rendering the video…", "success")
    return redirect(url_for("project", pid=pid))


@app.post("/project/<pid>/captions")
def edit_captions(pid):
    p = need(pid)
    if busy(p):
        return redirect(url_for("project", pid=pid))
    lines = request.form.get("captions", "").replace("\r", "").split("\n")
    segs = p.get("segments") or []
    lines = [l.strip() for l in lines][:len(segs)]
    for s, text in zip(segs, lines):
        if text:
            s["text"] = text
    db.update_project(pid, segments=segs, transcript="\n".join(s["text"] for s in segs))
    jobs.enqueue(pid, "render")
    flash("Captions saved. Re-rendering…", "success")
    return redirect(url_for("project", pid=pid))


@app.post("/project/<pid>/feedback")
def feedback(pid):
    p = need(pid)
    if busy(p):
        return redirect(url_for("project", pid=pid))
    text = request.form.get("feedback", "").strip()
    if not text:
        flash("Write what should change first.", "error")
        return redirect(url_for("project", pid=pid))
    if request.form.get("save_rule") == "on":
        db.add_rule(text, "correction")
    for s in p.get("scenes") or []:  # new plan → new visuals
        s["image"] = ""
    db.update_project(pid, scenes=[])
    jobs.enqueue(pid, "replan", feedback=text)
    flash("Re-planning with your correction" + (" (saved as a permanent rule)" if request.form.get("save_rule") == "on" else "") + "…", "success")
    return redirect(url_for("project", pid=pid))


@app.post("/project/<pid>/retry")
def retry(pid):
    need(pid)
    jobs.enqueue(pid, "full")
    flash("Retrying from where it stopped.", "success")
    return redirect(url_for("project", pid=pid))


@app.post("/project/<pid>/delete")
def delete(pid):
    p = need(pid)
    if p["status"] == "working":
        flash("Wait until processing finishes before deleting.", "error")
        return redirect(url_for("project", pid=pid))
    import shutil
    shutil.rmtree(db.PROJECTS / pid, ignore_errors=True)
    db.delete_project(pid)
    flash("Project deleted.", "success")
    return redirect(url_for("index"))


# ---------------- rules ----------------
@app.post("/rules/add")
def rule_add():
    db.add_rule(request.form.get("rule", ""), request.form.get("category", "preference"))
    return redirect(request.referrer or url_for("index"))


@app.post("/rules/<int:rid>/toggle")
def rule_toggle(rid):
    db.toggle_rule(rid)
    return redirect(request.referrer or url_for("index"))


@app.post("/rules/<int:rid>/delete")
def rule_delete(rid):
    db.delete_rule(rid)
    return redirect(request.referrer or url_for("index"))


@app.route("/rules/export")
def rules_export():
    rules = [r["rule"] for r in db.list_rules(active_only=True)]
    return Response("\n".join(rules), mimetype="text/plain",
                    headers={"Content-Disposition": "attachment; filename=creator_rules.txt"})


@app.post("/rules/import")
def rules_import():
    f = request.files.get("file")
    text = f.read().decode("utf-8", "ignore") if f else request.form.get("text", "")
    n = 0
    for line in text.splitlines():
        if line.strip():
            db.add_rule(line.strip(), "imported")
            n += 1
    flash(f"Imported {n} rules.", "success")
    return redirect(url_for("settings"))


# ---------------- settings + YouTube ----------------
@app.route("/settings")
def settings():
    reveal = request.args.get("reveal")
    return render_template("settings.html", keys=key_status(), hosted=HOSTED, reveal=reveal,
                           refresh_token=SERVICES[reveal].refresh_token() if reveal in SERVICES else None,
                           yt_token_in_env=bool(os.environ.get("YOUTUBE_REFRESH_TOKEN")),
                           drive_token_in_env=bool(os.environ.get("DRIVE_REFRESH_TOKEN")),
                           redirect_uri=callback_url(),
                           rules_env="\n".join(r["rule"] for r in db.list_rules(active_only=True)))


SERVICES = {"youtube": youtube_api, "drive": google_drive}
LABEL = {"youtube": "YouTube", "drive": "Google Drive"}


def callback_url():
    return request.url_root.rstrip("/") + url_for("google_callback")


@app.route("/google/connect/<service>")
def google_connect(service):
    if service not in SERVICES:
        abort(404)
    try:
        flow = SERVICES[service].make_flow(callback_url())
        url, state = flow.authorization_url(access_type="offline", prompt="consent")
        session["g_state"], session["g_verifier"], session["g_service"] = state, flow.code_verifier, service
        return redirect(url)
    except Exception as e:  # noqa: BLE001
        flash(str(e), "error")
        return redirect(url_for("settings"))


@app.route("/google/callback")
def google_callback():
    service = session.get("g_service", "drive")
    try:
        if request.args.get("error"):
            raise RuntimeError("Google said: " + request.args["error"])
        if request.args.get("state") != session.get("g_state"):
            raise RuntimeError("Login session mismatch – click Connect again.")
        flow = SERVICES[service].make_flow(callback_url())
        flow.code_verifier = session.pop("g_verifier", None)
        os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
        if request.url.startswith("http://") and request.host.split(":")[0] in ("127.0.0.1", "localhost"):
            os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"  # local PC only
        flow.fetch_token(authorization_response=request.url)
        rt = flow.credentials.refresh_token
        if not rt:
            raise RuntimeError("Google did not return a refresh token. Remove the app at "
                               "myaccount.google.com/permissions and connect again.")
        SERVICES[service].save_refresh_token(rt)
        flash(f"{LABEL[service]} connected! " + ("Now copy the refresh token below into your Environment so you never "
                                                 "have to log in again after a restart." if HOSTED else ""), "success")
        return redirect(url_for("settings", reveal=service if HOSTED else None))
    except Exception as e:  # noqa: BLE001
        flash(f"{LABEL.get(service, 'Google')} connection failed: " + str(e)[:400], "error")
        return redirect(url_for("settings"))


@app.post("/google/disconnect/<service>")
def google_disconnect(service):
    if service not in SERVICES:
        abort(404)
    db.delete_setting("youtube_refresh_token" if service == "youtube" else "drive_refresh_token")
    env = "YOUTUBE_REFRESH_TOKEN" if service == "youtube" else "DRIVE_REFRESH_TOKEN"
    flash(f"Disconnected (if {env} is set in Environment, remove it there too).", "success")
    return redirect(url_for("settings"))


@app.errorhandler(404)
def not_found(e):
    is_project = request.path.startswith("/project/")
    return render_template("notfound.html", is_project=is_project, hosted=HOSTED), 404


@app.route("/health")
def health():
    return {"ok": True}


@app.route("/diagnostics")
def diagnostics():
    """Quick self-check: open /diagnostics after logging in and send the result if something is stuck."""
    import shutil
    import render
    from PIL import features
    jobs.start()
    info = {"worker": jobs.health(), "hosted": HOSTED, "data_dir": str(db.DATA), "keys": key_status(),
            "pillow_text_shaping_raqm": features.check("raqm"), "system_ffmpeg": shutil.which("ffmpeg")}
    try:
        info["ffmpeg_used"] = render.ffmpeg_exe()
        import subprocess
        out = subprocess.run([info["ffmpeg_used"], "-hide_banner", "-version"], capture_output=True, text=True, timeout=30)
        info["ffmpeg_ok"] = out.returncode == 0
    except Exception as e:  # noqa: BLE001
        info["ffmpeg_error"] = str(e)[:300]
    return info


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    print(f"\n  YT Auto Studio is running →  http://127.0.0.1:{port}\n")
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=port, debug=False, threaded=True)
