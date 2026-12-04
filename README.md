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
      detection.py   YOLO object detection + per-object tracking
      db.py           SQLite storage (events, zones, alert rules)
      nlquery.py      Natural-language -> structured filters
      llm.py          Optional Claude-powered NL parsing (falls back to heuristics)
      auth.py         Password + JWT session auth
      ratelimit.py    Basic brute-force / abuse protection
    data/             SQLite DB, clips, thumbnails (created at runtime)
    serve_frontend.py Simple static server for the frontend (dev/local use)
    requirements.txt
  frontend/
    index.html, app.js   The web app (login, live view, search, alerts, playback)
  raspberry_pi/
    setup_pi_camera.sh   Turns a Raspberry Pi + camera module into an RTSP source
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

### Pointing it at a camera

There are two ways to feed it video, because they solve different problems:

**Option A — backend reads the camera directly.** Use this when the backend
runs on the same machine/network as the camera (your own PC, a Raspberry Pi).
In the "Live view" box, enter:
- `0` — your computer's built-in/USB webcam
- `rtsp://<ip>:8554/cam` — a real IP camera or a Raspberry Pi set up with
  `raspberry_pi/setup_pi_camera.sh`
- a path to a video file — useful for testing without any camera at all

Click **Start**.

**Option B — your browser supplies the camera.** Use this when the backend
runs somewhere with no physical camera of its own — a cloud container, a
GitHub Codespace, a remote server. Click **"Use my camera (browser)"** instead;
your browser will ask for camera permission, then stream your webcam straight
to the AI over the network. This works from any device with a camera and a
browser, regardless of where the backend itself is hosted.

Either way, detected people/vehicles/animals start appearing in the event feed
within a few seconds, each with a thumbnail and a short clip.

### Searching and setting alerts

Type into the "Ask the AI" box and either:
- **Search** — filters the event feed by what you typed
- **Set as alert rule** — saves it as a standing rule; any future matching
  detection shows up under "Recent alerts"

This works out of the box with a built-in rule-based parser (no API key
needed). If you set an `ANTHROPIC_API_KEY` environment variable before
starting the backend, it automatically upgrades to using Claude for much more
flexible natural-language understanding — same UI, smarter parsing.

## Security notes (read before exposing this to the internet)

This was built with security in mind from the start, but a few things are on
you before you expose it beyond your own machine/network:

1. **Set `CCTV_JWT_SECRET`** to a long random string as an environment
   variable in production. Without it, a secret is auto-generated and stored
   in `backend/data/.jwt_secret` — fine for local use, but you should own and
   rotate this yourself for a real deployment.
2. **Put it behind HTTPS.** Use a reverse proxy (Caddy is the easiest — it
   gets you free, automatic HTTPS certificates) in front of the backend before
   exposing it to any network you don't fully control.
3. **Set `CCTV_ALLOWED_ORIGINS`** to your real frontend URL (comma-separated
   if more than one) instead of the `localhost` default.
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

- `detection.py`'s `on_alert` hook is where you'd wire in push
  notifications/SMS/email/webhooks for real alerting instead of just the
  in-app feed.
- `db.py` has a `zones` table — the frontend doesn't yet have a drag-to-draw
  zone editor; zones currently default to "whole frame" and can be set via the
  `/api/zones` endpoint. A simple next step is a canvas overlay on the live
  view to draw rectangles and POST them.
- `nlquery.py`'s heuristic parser covers common phrasing; the `llm.py` hook
  is there so you can swap in a better model or richer prompt without
  touching anything else.
