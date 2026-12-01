# YT Auto Studio

**Audio daalo → poori video YouTube par.** Sab kuch free tools se.

What happens automatically after you upload a voice-over:

1. **Gemini** transcribes it with timings (Hindi, Hinglish, Gujarati, English).
2. **Gemini** splits it into scenes and writes the title, description, tags, hashtags and thumbnail text.
3. Each scene gets a **free visual**: Pexels/Pixabay stock **video clips** or photos (with slow camera motion), or free AI images from Pollinations. If nothing is found, it uses a coloured background.
4. **FFmpeg** renders the video with **captions timed to your voice** (proper हिंदी / ગુજરાતી fonts included).
5. A **thumbnail** is made.
6. The video is **uploaded to YouTube** (automatically or after you check it), optionally scheduled.

You can then fix a scene (new search word, new clip, or your own image/clip), fix caption spelling, or tell the AI what to change.
Tick "Remember" and that correction becomes a permanent rule for every future video.

You can upload **many audio files at once**. They are processed one after another in the background.

---

## Where to run it

| | Your Windows PC (recommended) | Render free |
|---|---|---|
| Speed | Fast (a 60 s Short in a few minutes) | Very slow (0.1 CPU) |
| Data kept? | Yes, always | Wiped on every restart/redeploy |
| YouTube login | Once | Once, if you save `YOUTUBE_REFRESH_TOKEN` |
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
2. Render → **New → Blueprint** → pick the repo. It uses the `Dockerfile` (ffmpeg and fonts included).
3. Fill in the Environment values it asks for. **`APP_PASSWORD` is required** online, otherwise anyone could post to your channel.
4. In Google Cloud, add the redirect URI `https://YOUR-APP.onrender.com/youtube/callback`.
5. Open the app → Settings → **Connect YouTube**. Copy the refresh token it shows into Render → Environment → `YOUTUBE_REFRESH_TOKEN`.
6. Settings → copy your rules box into the `CREATOR_RULES` Environment variable so your rules survive restarts.
7. Use **720p** and **"Stock photos"** on Render to keep rendering time reasonable. The free service sleeps after ~15 minutes without visits, so keep the project page open while a video is being made.

---

## C. Getting the free keys

### Gemini (required)
https://aistudio.google.com/app/apikey → **Create API key** → paste into `GEMINI_API_KEY`.
Each video uses about 2 Gemini calls. Free daily limits change; if they are reached, the app waits/retries or tells you, and **never switches to a paid service**.

### Pexels and Pixabay (strongly recommended, free)
- Pexels: https://www.pexels.com/api/ → sign up → copy the key into `PEXELS_API_KEY`.
- Pixabay: https://pixabay.com/api/docs/ → log in → your key is shown in the "Parameters" section → `PIXABAY_API_KEY`.

Without either key, only Pollinations AI images are used. They are free but slow without a key: about 1 image every 15 seconds.

### YouTube upload (one-time setup, ~10 minutes)
1. https://console.cloud.google.com/ → create a project (any name).
2. **APIs & Services → Library** → search **YouTube Data API v3** → **Enable**.
3. **Google Auth Platform / OAuth consent screen** → External → fill app name and your email. Under **Audience**, add your own Gmail as a test user.
4. **Clients / Credentials → Create OAuth client → Web application**.
   Authorized redirect URI: `http://127.0.0.1:5000/youtube/callback` (PC) and/or your Render URL + `/youtube/callback`.
5. Copy the **Client ID** and **Client secret** into `.env` (`YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`) and restart.
6. **Important – so you don't have to log in every week:** OAuth consent screen → Audience → **Publish app** ("In production").
   You don't need Google verification for your own channel. On login you'll see "Google hasn't verified this app": click **Advanced → Go to … (unsafe)**. It's your own app.
   In "Testing" mode Google expires the login every 7 days.
7. In the app: **Settings → Connect YouTube** → pick your channel → Allow. Done.

Notes:
- Start with **Private** uploads until you're happy with the results.
- YouTube may lock uploads from brand-new, unverified API projects to private. If that happens, apply for an API audit in Google Cloud, or upload as private and switch to public by hand in YouTube Studio.
- Custom thumbnails need a phone-verified channel. Shorts don't use custom thumbnails.
- Vertical videos up to 3 minutes are uploaded as Shorts (`#Shorts` is added).
- If a video uses AI-generated images, it is marked as altered/synthetic content, as YouTube requires for realistic AI visuals.

---

## D. Optional: your own AI video model (Wan2.2 etc.)

Models like Wan2.2 need an NVIDIA GPU with at least 24 GB memory, so they can't run on a normal laptop or free hosting.
If you ever have such a machine (or rent one), run a small server there that accepts
`POST {prompt, width, height, seconds}` and returns an MP4. Then put its address in `CUSTOM_VIDEO_API_URL`.
Choose "Stock video clips" or "AI images" as the visual type, and each scene will try your server first.

---

## Files

| File | What it does |
|---|---|
| `app.py` | Web pages and buttons |
| `jobs.py` | Background queue running the whole pipeline |
| `ai.py` | Gemini: timed transcript, scene plan, SEO |
| `visuals.py` | Free visuals: Pexels, Pixabay, Pollinations, fallback |
| `render.py` | FFmpeg video, captions, thumbnail |
| `youtube_api.py` | Official YouTube upload |
| `db.py` | Local SQLite storage (`data/`) |
| `fonts/` | Noto Sans fonts (SIL Open Font License, see `fonts/OFL.txt`) |

## Rules to stay safe on YouTube
- Only use audio you own or have rights to.
- Pexels/Pixabay footage is free to use. The app credits the sources in the description anyway.
- Don't use the app to publish misleading content. Review before making videos public.
