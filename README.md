# Sentinel AI — your AI security camera system

You own this codebase outright. This is a working product: an object-detection
AI watches a video source (your webcam, a phone, or a real IP/Raspberry Pi
camera), logs everything it sees, and lets you search footage or set alert
rules by typing plain English — e.g. *"show me anyone near the driveway after
10pm"* or *"alert me if a person lingers at the front door"*.

## What's inside

```
ai-cctv/
  backend/           FastAPI server: detection engine, database, auth, API
    app/
      main.py        API routes
      detection.py   YOLO object detection + per-object tracking (multi-camera aware)
      db.py           SQLite storage (cameras, events, zones, alert rules, device tokens)
      nlquery.py      Natural-language -> structured filters
      llm.py          Optional Claude-powered NL parsing (falls back to heuristics)
      auth.py         Password + JWT session auth
      ratelimit.py    Basic brute-force / abuse protection
      push.py         Firebase push notifications (phone alerts)
    data/             SQLite DB, clips, thumbnails (created at runtime)
    serve_frontend.py Simple static server for the frontend (dev/local use)
    requirements.txt
  frontend/
    index.html, app.js          The web app (cameras, live view, search, alerts, playback)
    firebase-config.json        Your Firebase web app config (fill in for push notifications)
    firebase-messaging-sw.js    Service worker that receives push notifications in the background
  raspberry_pi/
    setup_pi_camera.sh      Turns a Raspberry Pi + camera module into an RTSP source
    pi_push_client.py       Pushes frames from a Pi straight to the cloud backend (no RTSP needed)
    setup_push_client.sh    Installs pi_push_client.py as an auto-starting systemd service
```

## Running it locally

```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

In another terminal:

```bash
cd backend
python serve_frontend.py
```

Open **http://localhost:8080**. First time, you'll be asked to set an owner
password — that's your login for the app from then on.

The app is one responsive interface that works as both a control-room
dashboard (desktop — sidebar nav: Live / Events / Cameras / Alerts) and a
simple camera app (phone — same four sections as a bottom tab bar). The live
view is styled like a real camera monitor: corner brackets, a REC indicator,
and a live clock baked into the feed.

### Cameras (multiple supported)

The system supports any number of cameras running at once — each gets its own
events, zones, and (optionally) its own alert rules. Add one from the
**Cameras** panel (give it a name like "Front door"), then select it and pick
how it gets video, because there are two ways to feed it, solving different
problems:

**Option A — backend reads the camera directly.** Use this when the backend
runs on the same machine/network as the camera (your own PC, a Raspberry Pi
on the local network). In the "Live view" box, enter:
- `0` — your computer's built-in/USB webcam
- `rtsp://<ip>:8554/cam` — a real IP camera or a Raspberry Pi set up with
  `raspberry_pi/setup_pi_camera.sh`
- a path to a video file — useful for testing without any camera at all

Click **Start (RTSP/file/index)**.

**Option B — the camera pushes frames to the backend.** Use this when the
backend runs somewhere with no physical camera of its own — a cloud
container, a GitHub Codespace, a remote server — or the camera is behind a
home router with no port forwarding. Either:
- Click **"Use my camera (browser)"** — your browser asks for camera
  permission, then streams straight to the AI over the network; or
- Run `raspberry_pi/pi_push_client.py` on a Raspberry Pi (see
  `raspberry_pi/setup_push_client.sh`) — same idea, but from a real,
  always-on camera instead of a browser tab.

Either way, detected people/vehicles/animals start appearing in that camera's
event feed within a few seconds, each with a thumbnail and a short clip. All
running cameras share one loaded detection model, so adding cameras doesn't
multiply memory use.

### Searching and setting alerts

Type into the "Ask the AI" box and either:
- **Search** — filters the event feed by what you typed
- **Set as alert rule** — saves it as a standing rule; any future matching
  detection shows up under "Recent alerts"

This works out of the box with a built-in rule-based parser (no API key
needed). If you set `ANTHROPIC_API_KEY` in `backend/.env` (see **Configuration**
below) before starting the backend, it automatically upgrades to using Claude
for much more flexible natural-language understanding — same UI, smarter parsing.

By default a rule only fires for the camera you were viewing when you created
it. Check **"Apply this alert rule to all cameras"** to make it fire for every
camera instead.

### Zones (draw them on the live view)

Click **"Draw a zone"** under the live view, then click-drag a box over the
area you care about (driveway, front door, etc.) and name it when prompted.
Named zones show as colored outlines on the live view and in the list below
it, with a **Remove** button. Once a zone exists, you can refer to it by name
in both search and alert rules — e.g. *"alert me if a person lingers in the
driveway after 10pm"*. Zones are per-camera, so the same name can mean
different areas on different cameras.

## Configuration (`backend/.env` — no terminal needed)

All optional settings (push notifications, CORS, the Claude upgrade above,
etc.) live in one plain-text file: **`backend/.env`**. It doesn't exist yet in
a fresh checkout — copy `backend/.env.example` to `backend/.env` (in the file
explorer: right-click `.env.example` -> duplicate/copy, then rename the copy
to `.env`), open it, fill in the values you want, save, and restart the
backend. No `export` commands, no retyping anything each session — it's just
a file you edit. It's already in `.gitignore`, so it never gets pushed to
GitHub.

## Push notifications (phone alerts)

Alerts always show up in the app's "Recent alerts" feed. To also get a real
notification on your phone/desktop when one fires, wire up Firebase Cloud
Messaging (it's free):

1. Go to the [Firebase console](https://console.firebase.google.com), create
   a project (or use an existing one).
2. **Backend credential** — Project settings (gear icon) -> *Service
   accounts* -> **Generate new private key**. This downloads a JSON file.
   Drag that file into the `backend` folder (rename it to something simple
   like `firebase-key.json`), then in `backend/.env` set:
   `FIREBASE_SERVICE_ACCOUNT_PATH=firebase-key.json`
   Keep this file private — it's an admin credential for your whole project
   (it's already covered by `.gitignore`, so it won't get pushed to GitHub).
3. **Web app config** — Project settings -> *General* -> *Your apps* -> add a
   **Web app** (the `</>` icon) if you haven't already. Copy the `firebaseConfig`
   object it gives you.
4. **VAPID key** — Project settings -> *Cloud Messaging* -> *Web Push
   certificates* -> **Generate key pair**.
5. Fill in `frontend/firebase-config.json` with the values from steps 3-4
   (`apiKey`, `authDomain`, `projectId`, `storageBucket`, `messagingSenderId`,
   `appId`, and `vapidKey`).
6. Restart the backend and reload the web app. You'll see an **"Enable phone
   alerts"** button — click it and accept the browser's notification
   permission prompt.

If any of this isn't set up, the app behaves exactly the same — alerts just
stay in-app only. `/api/health` shows `"push_enabled": true/false` so you can
confirm it's wired up correctly.

## Security notes (read before exposing this to the internet)

This was built with security in mind from the start, but a few things are on
you before you expose it beyond your own machine/network:

1. **Set `CCTV_JWT_SECRET`** (in `backend/.env`) to a long random string in
   production. Without it, a secret is auto-generated and stored in
   `backend/data/.jwt_secret` — fine for local use, but you should own and
   rotate this yourself for a real deployment.
2. **Put it behind HTTPS.** Use a reverse proxy (Caddy is the easiest — it
   gets you free, automatic HTTPS certificates) in front of the backend before
   exposing it to any network you don't fully control.
3. **Set `CCTV_ALLOWED_ORIGINS`** (in `backend/.env`) to your real frontend
   URL (comma-separated if more than one) instead of the `localhost` default.
4. **Don't port-forward your camera's RTSP port to the public internet.**
   Keep the camera on your local network; only expose the Sentinel AI web app
   itself (behind HTTPS + login) if you need remote access.
5. Login is rate-limited (5 attempts/minute/IP) and passwords are hashed with
   bcrypt — never stored in plain text.
6. All API routes (events, clips, camera control, rules) require a valid
   login token. Clips and thumbnails are never publicly accessible.

## Building the physical camera

See the conversation / `raspberry_pi/setup_pi_camera.sh` — short version:

1. Buy a Raspberry Pi (Zero 2 W is enough) + the official Camera Module.
2. Flash Raspberry Pi OS, SSH in, copy `setup_pi_camera.sh` over, run it.
3. It prints an RTSP URL — paste that into the web app's camera source field.

This is the same backend code either way; swapping hardware is a one-line
config change, not a rewrite.

## Extending it

- `main.py`'s `on_alert` function is where alerts fan out — it already
  writes to the in-app feed and sends a Firebase push; add SMS/email/webhooks
  there too if you want more channels.
- `db.py` has a `zones` table, scoped per camera, with a drag-to-draw editor
  in the frontend (canvas overlay on the live view) — see `/api/cameras/{camera_id}/zones`
  for the underlying API if you want to set zones programmatically instead.
- `nlquery.py`'s heuristic parser covers common phrasing; the `llm.py` hook
  is there so you can swap in a better model or richer prompt without
  touching anything else.
