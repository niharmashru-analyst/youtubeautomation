"""Google Drive upload (scope drive.file: the app can only see files it created itself)."""
import os
import re

import db
from youtube_api import client_config, client_id, client_secret, TOKEN_URI

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
FOLDER_MIME = "application/vnd.google-apps.folder"


class DriveError(RuntimeError):
    pass


def make_flow(redirect_uri):
    from google_auth_oauthlib.flow import Flow
    flow = Flow.from_client_config(client_config(redirect_uri), scopes=SCOPES, autogenerate_code_verifier=True)
    flow.redirect_uri = redirect_uri
    return flow


def save_refresh_token(token):
    if token:
        db.set_setting("drive_refresh_token", token)


def refresh_token():
    return db.get_setting("drive_refresh_token") or os.environ.get("DRIVE_REFRESH_TOKEN", "").strip()


def connected():
    return bool(refresh_token()) and bool(client_id())


def _service():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    rt = refresh_token()
    if not rt:
        raise DriveError("Google Drive is not connected. Open Settings → Connect Google Drive (one time).")
    creds = Credentials(token=None, refresh_token=rt, token_uri=TOKEN_URI,
                        client_id=client_id(), client_secret=client_secret(), scopes=SCOPES)
    try:
        creds.refresh(Request())
    except Exception as e:  # noqa: BLE001
        if "invalid_grant" in str(e):
            raise DriveError("Google Drive login expired or was revoked. Reconnect in Settings. "
                             "Tip: set your Google OAuth app to 'In production' so it stops expiring every 7 days.")
        raise
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def _folder_exists(svc, fid):
    try:
        f = svc.files().get(fileId=fid, fields="id,trashed").execute()
        return not f.get("trashed")
    except Exception:  # noqa: BLE001
        return False


def _create_folder(svc, name, parent=None):
    body = {"name": name, "mimeType": FOLDER_MIME}
    if parent:
        body["parents"] = [parent]
    return svc.files().create(body=body, fields="id,webViewLink").execute()


def main_folder(svc):
    """The 'YT Auto Studio' folder in My Drive (or DRIVE_FOLDER_ID if you set one)."""
    fid = os.environ.get("DRIVE_FOLDER_ID", "").strip() or db.get_setting("drive_folder_id")
    if fid and _folder_exists(svc, fid):
        return fid
    name = os.environ.get("DRIVE_FOLDER_NAME", "YT Auto Studio").strip() or "YT Auto Studio"
    q = f"name = '{name.replace(chr(39), '')}' and mimeType = '{FOLDER_MIME}' and trashed = false"
    found = svc.files().list(q=q, fields="files(id)", pageSize=1).execute().get("files", [])
    fid = found[0]["id"] if found else _create_folder(svc, name)["id"]
    db.set_setting("drive_folder_id", fid)
    return fid


def upload_project(files, folder_title, log=None):
    """files: list of (local_path, mime_type). Returns the web link of the project folder."""
    from googleapiclient.http import MediaFileUpload
    svc = _service()
    parent = main_folder(svc)
    title = re.sub(r"[\\/:*?\"<>|]+", " ", folder_title).strip()[:120] or "Video"
    folder = _create_folder(svc, title, parent)
    for path, mime in files:
        if not path or not os.path.exists(path):
            continue
        media = MediaFileUpload(str(path), mimetype=mime, resumable=True, chunksize=8 * 1024 * 1024)
        req = svc.files().create(body={"name": os.path.basename(path), "parents": [folder["id"]]},
                                 media_body=media, fields="id")
        resp = None
        while resp is None:
            status, resp = req.next_chunk()
            if status and log:
                log(f"Uploading {os.path.basename(path)} to Drive… {int(status.progress() * 100)}%")
        if log:
            log(f"Saved to Drive: {os.path.basename(path)}")
    return folder.get("webViewLink") or f"https://drive.google.com/drive/folders/{folder['id']}"
