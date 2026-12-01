"""SQLite storage for projects, creator rules and the YouTube token."""
import os
import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR", str(ROOT / "data"))).resolve()
PROJECTS = DATA / "projects"
DB_PATH = DATA / "studio.sqlite3"
for _p in (DATA, PROJECTS):
    _p.mkdir(parents=True, exist_ok=True)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def init():
    with connect() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS projects(
            id TEXT PRIMARY KEY,
            name TEXT,
            created_at TEXT,
            updated_at TEXT,
            status TEXT,            -- queued, working, review, uploaded, error
            step TEXT,              -- human readable current step
            progress INTEGER DEFAULT 0,
            options TEXT,           -- JSON: ratio, language, platform, style, captions, auto_upload, privacy, category
            audio_path TEXT,
            duration REAL,
            transcript TEXT,
            segments TEXT,          -- JSON list of {start,end,text}
            scenes TEXT,            -- JSON list of scenes
            seo TEXT,               -- JSON
            video_path TEXT,
            thumb_path TEXT,
            youtube_id TEXT,
            drive_url TEXT,
            log TEXT DEFAULT '',
            error TEXT DEFAULT '')""")
        cols = {r["name"] for r in con.execute("PRAGMA table_info(projects)")}
        if "drive_url" not in cols:
            con.execute("ALTER TABLE projects ADD COLUMN drive_url TEXT")
        con.execute("""CREATE TABLE IF NOT EXISTS rules(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule TEXT NOT NULL UNIQUE,
            category TEXT DEFAULT 'preference',
            active INTEGER DEFAULT 1,
            created_at TEXT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS settings(
            key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)""")
    # Rules kept in an environment variable survive free-hosting restarts.
    for line in os.environ.get("CREATOR_RULES", "").splitlines():
        if line.strip():
            add_rule(line.strip(), "from-env")


# ---------- projects ----------
JSON_FIELDS = {"options", "segments", "scenes", "seo"}


def get_project(pid):
    with connect() as con:
        r = con.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not r:
        return None
    p = dict(r)
    for k in JSON_FIELDS:
        try:
            p[k] = json.loads(p[k]) if p[k] else ({} if k in ("options", "seo") else [])
        except Exception:
            p[k] = {} if k in ("options", "seo") else []
    return p


def list_projects(limit=60):
    with connect() as con:
        return [dict(r) for r in con.execute(
            "SELECT id,name,created_at,status,step,progress,youtube_id,drive_url FROM projects ORDER BY created_at DESC LIMIT ?",
            (limit,))]


def create_project(pid, name, options, audio_path):
    with connect() as con:
        con.execute("""INSERT INTO projects(id,name,created_at,updated_at,status,step,progress,options,audio_path)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (pid, name, now(), now(), "queued", "Waiting in queue", 0, json.dumps(options), str(audio_path)))


ALLOWED = {"name", "status", "step", "progress", "options", "duration", "transcript", "segments",
           "scenes", "seo", "video_path", "thumb_path", "youtube_id", "drive_url", "error"}


def update_project(pid, **fields):
    fields = {k: v for k, v in fields.items() if k in ALLOWED}
    if not fields:
        return
    for k in list(fields):
        if k in JSON_FIELDS and not isinstance(fields[k], str):
            fields[k] = json.dumps(fields[k], ensure_ascii=False)
    fields["updated_at"] = now()
    with connect() as con:
        con.execute("UPDATE projects SET " + ",".join(f"{k}=?" for k in fields) + " WHERE id=?",
                    tuple(fields.values()) + (pid,))


def log(pid, message):
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {message}\n"
    with connect() as con:
        con.execute("UPDATE projects SET log=COALESCE(log,'')||? WHERE id=?", (line, pid))


def delete_project(pid):
    with connect() as con:
        con.execute("DELETE FROM projects WHERE id=?", (pid,))


def unfinished_projects():
    with connect() as con:
        return [r["id"] for r in con.execute(
            "SELECT id FROM projects WHERE status IN ('queued','working') ORDER BY created_at")]


# ---------- creator rules ----------
def add_rule(rule, category="preference"):
    rule = (rule or "").strip()[:1000]
    if not rule:
        return
    with connect() as con:
        con.execute("INSERT OR IGNORE INTO rules(rule,category,created_at) VALUES(?,?,?)",
                    (rule, category[:60], now()))


def list_rules(active_only=False):
    q = "SELECT * FROM rules" + (" WHERE active=1" if active_only else "") + " ORDER BY id DESC"
    with connect() as con:
        return [dict(r) for r in con.execute(q)]


def toggle_rule(rid):
    with connect() as con:
        con.execute("UPDATE rules SET active=1-active WHERE id=?", (rid,))


def delete_rule(rid):
    with connect() as con:
        con.execute("DELETE FROM rules WHERE id=?", (rid,))


# ---------- settings ----------
def get_setting(key, default=None):
    with connect() as con:
        r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def set_setting(key, value):
    with connect() as con:
        con.execute("INSERT OR REPLACE INTO settings(key,value,updated_at) VALUES(?,?,?)", (key, value, now()))


def delete_setting(key):
    with connect() as con:
        con.execute("DELETE FROM settings WHERE key=?", (key,))
