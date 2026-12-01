# YT Auto Studio

**Audio daalo → poori video Google Drive (ya YouTube) par.** Sab kuch free tools se.

What happens automatically after you upload a voice-over:

1. **Gemini** transcribes it with timings (Hindi, Hinglish, Gujarati, English).
2. **Gemini** splits it into scenes and writes the title, description, tags, hashtags and thumbnail text.
3. Each scene gets a **free visual** with slow camera motion: either an **AI image made for that exact line** (Pollinations, default) or a **real free photo** (Unsplash, Openverse, Wikimedia Commons). If nothing is found, it uses a coloured background.
4. **FFmpeg** renders the video with **captions timed to your voice** (proper हिंदी / ગુજરાતી fonts included).
5. A **thumbnail** is made.
6. Everything is **saved to your Google Drive**, in a folder per video: the MP4, thumbnail, captions `.srt`, and a `youtube_details.txt` with title, description and tags ready to copy.
   You can open it on your phone and post it from the YouTube app or YouTube Studio. Or choose **direct YouTube upload** instead.

You can then fix a scene (new search word, new clip, or your own image/clip), fix caption spelling, or tell the AI what to change.
Tick "Remember" and that correction becomes a permanent rule for every future video.

You can upload **many audio files at once**. They are processed one after another in the background.

---

## Where to run it

| | Your Windows PC (recommended) | Render free |
|---|---|---|
| Speed | Fast (a 60 s Short in a few minutes) | Very slow (0.1 CPU) |
| Data kept? | Yes, always | Wiped on every restart/redeploy |
| Google login | Once | Once, if you save `DRIVE_REFRESH_TOKEN` |
| Cost | Free | Free |

---

## A. Run on your Windows PC (step by step)

1. Install **Python 3.12** from https://www.python.org/downloads/ and tick **"Add python.exe to PATH"** on the first install screen.
2. Unzip this folder somewhere, e.g. `Documents\yt-auto-studio`.
3. Double-click **`start.bat`**.
   - The first time, it installs everything (5–10 minutes, only once).
   - Notepad then opens the `.env` file. Paste your keys (see section C), **save**, and close Notepad.
4. Your browser opens at **http://127.0.0.1:5000**. Keep the black window open while you use the app.
5. Next time, just double-click `start.bat` again.

Changed something in `.env`? Close the black window and run `start.bat` again.
Keep the laptop on charger while rendering.

---

## B. Run on Render (online, free, slow)

1. Put this folder in a **private** GitHub repository. `.env` and `data/` are ignored automatically; never upload them.
2. Render → **New → Blueprint** → pick the repo. It uses the `Dockerfile` (ffmpeg and Hindi/Gujarati text support included).
   If you already have an older **Python** service, don't reuse it: its old start command and missing text libraries cause problems.
   Delete it and create the Blueprint (Docker) service instead.
3. Fill in the Environment values it asks for. **`APP_PASSWORD` is required** online, otherwise anyone could post to your channel.
4. In Google Cloud, add the redirect URI `https://YOUR-APP.onrender.com/google/callback`.
5. Open the app → Settings → **Connect Drive**. Copy the refresh token it shows into Render → Environment → `DRIVE_REFRESH_TOKEN`. Do the same for YouTube if you use it.
6. Settings → copy your rules box into the `CREATOR_RULES` Environment variable so your rules survive restarts.
7. Use **720p** on Render to keep rendering time reasonable. The free service sleeps after ~15 minutes without visits, so keep the project page open while a video is being made.

---

## C. Getting the free keys

### Gemini (required)
https://aistudio.google.com/app/apikey → **Create API key** → paste into `GEMINI_API_KEY`.
Each video uses about 2 Gemini calls. Free daily limits change; if they are reached, the app waits/retries or tells you, and **never switches to a paid service**.

### Visuals – no key needed
- **AI images (default):** Pollinations works without any key, but slowly (about 1 image every 15 seconds; anonymous images may carry a small watermark).
  For speed, get a free key at https://enter.pollinations.ai and put it in `POLLINATIONS_API_KEY`.
- **Real photos:** Openverse and Wikimedia Commons need no key. Only licences that allow commercial use and editing are picked, and the photographer credits are added to the YouTube description automatically.
- **Unsplash (optional, best real photos):** https://unsplash.com/oauth/applications → New Application → copy the **Access Key** into `UNSPLASH_ACCESS_KEY`. Free limit: 50 searches per hour, about 3 Shorts per hour.
- **Pexels / Pixabay:** they are not giving out new API keys right now. If you already have a key, add it and the "Stock video clips" option appears.

### Google Drive upload (one-time setup, ~10 minutes)
1. https://console.cloud.google.com/ → create a project (any name).
2. **APIs & Services → Library** → search **Google Drive API** → **Enable**.
   (Optional: also enable **YouTube Data API v3** if you want direct YouTube upload.)
3. **Google Auth Platform / OAuth consent screen** → External → fill app name and your email. Under **Audience**, add your own Gmail as a test user.
4. **Clients / Credentials → Create OAuth client → Web application**.
   Authorized redirect URI: `http://127.0.0.1:5000/google/callback` (PC) and/or your Render URL + `/google/callback`.
5. Copy the **Client ID** and **Client secret** into `.env` (`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`) and restart.
6. **Important – so you don't have to log in every week:** OAuth consent screen → Audience → **Publish app** ("In production").
   On login you may see "Google hasn't verified this app": click **Advanced → Go to … (unsafe)**. It's your own app.
   In "Testing" mode Google expires the login every 7 days.
7. In the app: **Settings → Connect Drive** → Allow. Done.

The app uses the limited `drive.file` permission, so it can only see the files it creates itself, not the rest of your Drive.
Videos go to a folder called **YT Auto Studio** (change it with `DRIVE_FOLDER_NAME`).

**Posting from Drive to YouTube by hand:** open the video's folder, download the MP4, upload it in the YouTube app, and copy the title, description and tags from `youtube_details.txt`.
In YouTube Studio you can also add `captions.srt` under Subtitles.
If the details file says the video uses AI images, answer **Yes** to "Altered or synthetic content".

### Direct YouTube upload (optional)
Enable **YouTube Data API v3** (step 2 above), then Settings → **Connect YouTube**, and choose "Upload to YouTube" when creating a video.
- Start with **Private** uploads.
- YouTube may lock uploads from brand-new, unverified API projects to private. If that happens, apply for an API audit in Google Cloud, or switch to public by hand in YouTube Studio.
- Vertical videos up to 3 minutes are uploaded as Shorts (`#Shorts` is added).

---

## D. Optional: your own AI video model (Wan2.2 etc.)

Models like Wan2.2 need an NVIDIA GPU with at least 24 GB memory, so they can't run on a normal laptop or free hosting.
If you ever have such a machine (or rent one), run a small server there that accepts
`POST {prompt, width, height, seconds}` and returns an MP4. Then put its address in `CUSTOM_VIDEO_API_URL`.
Choose "Stock video clips" or "AI images" as the visual type, and each scene will try your server first.

---

## Something stuck?
Open **`/diagnostics`** in the app (e.g. `https://your-app.onrender.com/diagnostics`, after logging in).
It shows whether the background worker is running, what it is working on, whether FFmpeg works, and which keys are set.
On a project page, open **Show log**. Send these two things when asking for help.

## Files

| File | What it does |
|---|---|
| `app.py` | Web pages and buttons |
| `jobs.py` | Background queue running the whole pipeline |
| `ai.py` | Gemini: timed transcript, scene plan, SEO |
| `visuals.py` | Free visuals: Pollinations AI, Unsplash, Openverse, Wikimedia (+ Pexels/Pixabay if you have a key) |
| `render.py` | FFmpeg video, captions, thumbnail |
| `google_drive.py` | Google Drive upload |
| `youtube_api.py` | Official YouTube upload (optional) |
| `db.py` | Local SQLite storage (`data/`) |
| `fonts/` | Noto Sans fonts (SIL Open Font License, see `fonts/OFL.txt`) |

## Rules to stay safe on YouTube
- Only use audio you own or have rights to.
- Only freely licensed photos are used, and their credits are added to the description automatically. Keep them there.
- Don't use the app to publish misleading content. Review before making videos public.
