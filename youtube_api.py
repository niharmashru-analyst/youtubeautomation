"""Official YouTube Data API v3 upload with a long-lived refresh token (log in once)."""
import os
import time

import db

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
TOKEN_URI = "https://oauth2.googleapis.com/token"


class YouTubeError(RuntimeError):
    pass


def client_id():
    return (os.environ.get("GOOGLE_CLIENT_ID") or os.environ.get("YOUTUBE_CLIENT_ID") or "").strip()


def client_secret():
    return (os.environ.get("GOOGLE_CLIENT_SECRET") or os.environ.get("YOUTUBE_CLIENT_SECRET") or "").strip()


def client_config(redirect_uri):
    cid, secret = client_id(), client_secret()
    if not cid or not secret:
        raise YouTubeError("Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to your .env / Render Environment first.")
    return {"web": {"client_id": cid, "client_secret": secret,
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": TOKEN_URI,
                    "redirect_uris": [redirect_uri]}}


def make_flow(redirect_uri):
    from google_auth_oauthlib.flow import Flow
    flow = Flow.from_client_config(client_config(redirect_uri), scopes=SCOPES, autogenerate_code_verifier=True)
    flow.redirect_uri = redirect_uri
    return flow


def save_refresh_token(token):
    if token:
        db.set_setting("youtube_refresh_token", token)


def refresh_token():
    return db.get_setting("youtube_refresh_token") or os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip()


def connected():
    return bool(refresh_token()) and bool(client_id())


def credentials():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    rt = refresh_token()
    if not rt:
        raise YouTubeError("YouTube is not connected. Open Settings → Connect YouTube (one time).")
    creds = Credentials(token=None, refresh_token=rt, token_uri=TOKEN_URI,
                        client_id=client_id(), client_secret=client_secret(), scopes=SCOPES)
    try:
        creds.refresh(Request())
    except Exception as e:  # noqa: BLE001
        if "invalid_grant" in str(e):
            raise YouTubeError("YouTube login expired or was revoked. Reconnect in Settings. "
                               "Tip: set your Google OAuth app to 'In production' so it stops expiring every 7 days.")
        raise
    return creds


def upload(video_path, thumb_path, title, description, tags, privacy="private", category="22",
           shorts=False, ai_content=False, language=None, publish_at=None, log=None):
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    from googleapiclient.errors import HttpError
    service = build("youtube", "v3", credentials=credentials(), cache_discovery=False)
    title = (title or "Untitled").replace("<", "").replace(">", "")
    if shorts and "#shorts" not in (title + description).lower():
        description = (description + "\n\n#Shorts").strip()
    # YouTube limits: title 100 chars, description 5000 bytes, tags 500 chars total.
    tags_out, total = [], 0
    for t in tags or []:
        t = t.replace("<", "").replace(">", "").strip()
        if t and total + len(t) + 2 <= 480:
            tags_out.append(t)
            total += len(t) + 2
    status = {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}
    if publish_at and privacy == "private":
        status["publishAt"] = publish_at
    if ai_content:
        status["containsSyntheticMedia"] = True
    snippet = {"title": title[:100], "description": description.encode("utf-8")[:4900].decode("utf-8", "ignore"),
               "tags": tags_out, "categoryId": str(category or "22")}
    if language:
        snippet["defaultLanguage"] = language
        snippet["defaultAudioLanguage"] = language
    body = {"snippet": snippet, "status": status}

    def _insert(b):
        media = MediaFileUpload(str(video_path), chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4")
        req = service.videos().insert(part="snippet,status", body=b, media_body=media)
        response, retries = None, 0
        while response is None:
            try:
                status_, response = req.next_chunk()
                if status_ and log:
                    log(f"Uploading to YouTube… {int(status_.progress() * 100)}%")
            except HttpError as e:
                if e.resp.status in (500, 502, 503, 504) and retries < 5:
                    retries += 1
                    time.sleep(2 ** retries)
                    continue
                raise
        return response

    try:
        result = _insert(body)
    except HttpError as e:
        msg = str(e)
        if "containsSyntheticMedia" in msg or "defaultLanguage" in msg or "invalidLanguage" in msg:
            body["status"].pop("containsSyntheticMedia", None)
            body["snippet"].pop("defaultLanguage", None)
            body["snippet"].pop("defaultAudioLanguage", None)
            result = _insert(body)
        elif "uploadLimitExceeded" in msg:
            raise YouTubeError("YouTube daily upload limit reached for this channel. Try again tomorrow.")
        elif "quotaExceeded" in msg:
            raise YouTubeError("YouTube API daily quota used up for your Google Cloud project. Try again tomorrow.")
        else:
            raise YouTubeError("YouTube upload failed: " + msg[:500])
    vid = result.get("id")
    thumb_ok = False
    if thumb_path and os.path.exists(thumb_path) and not shorts:
        try:
            service.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumb_path), mimetype="image/jpeg")).execute()
            thumb_ok = True
        except Exception as e:  # noqa: BLE001
            if log:
                log("Custom thumbnail not set (channel may need phone verification): " + str(e)[:160])
    return vid, thumb_ok
