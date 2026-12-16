import os
from datetime import datetime
from typing import Dict, Optional, Union

from dotenv import load_dotenv
# Load backend/.env (if present) before anything below reads an env var —
# this means config lives in one plain file you edit in the Explorer sidebar,
# no terminal/export commands needed. See backend/.env.example.
load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

import numpy as np
import cv2
from fastapi import FastAPI, Depends, HTTPException, status, Body, UploadFile, File
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import db, auth, nlquery, push
from .ratelimit import login_rate_limit, api_rate_limit
from .detection import DetectionEngine, BrowserDetectionEngine

app = FastAPI(title="AI CCTV API")

# Lock this down to your real frontend origin(s) in production (see README).
ALLOWED_ORIGINS = os.environ.get("CCTV_ALLOWED_ORIGINS", "http://localhost:8080").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# One engine per running camera, keyed by camera_id. A camera with no entry
# here simply isn't currently streaming (its events/zones/rules still exist).
engines: Dict[str, Union[DetectionEngine, BrowserDetectionEngine]] = {}
recent_alerts = []  # simple in-memory alert feed, most recent first


def on_alert(event, rule):
    recent_alerts.insert(0, {"event": event, "rule_text": rule["rule_text"], "triggered_at": datetime.utcnow().isoformat()})
    del recent_alerts[50:]
    print(f"[ALERT] camera '{event.get('camera_id')}': rule '{rule['rule_text']}' matched event {event['id']} ({event['object_class']} in {event['zone']})")
    camera = db.get_camera(event.get("camera_id"))
    camera_name = camera["name"] if camera else event.get("camera_id", "camera")
    push.send_alert_push(
        title=f"Sentinel AI — {camera_name}",
        body=f"{event['object_class']} in {event['zone']}: \"{rule['rule_text']}\"",
        data={"event_id": event["id"], "camera_id": event.get("camera_id")},
    )


@app.on_event("startup")
def startup():
    db.init_db()


def _get_engine_or_404(camera_id: str):
    engine = engines.get(camera_id)
    if engine is None:
        raise HTTPException(400, f"Camera '{camera_id}' is not running.")
    return engine


# ---------- Auth ----------

class SetupBody(BaseModel):
    password: str


class LoginBody(BaseModel):
    password: str


@app.get("/api/auth/status")
def auth_status():
    return {"owner_configured": auth.is_owner_configured()}


@app.post("/api/auth/setup")
def setup_owner(body: SetupBody):
    if auth.is_owner_configured():
        raise HTTPException(400, "Owner password already set. Use /api/auth/login instead.")
    if len(body.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters.")
    auth.set_owner_password(body.password)
    return {"status": "ok"}


@app.post("/api/auth/login")
def login(body: LoginBody, _rl=Depends(login_rate_limit)):
    if not auth.verify_owner_password(body.password):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect password.")
    token = auth.create_access_token()
    return {"access_token": token, "token_type": "bearer"}


# ---------- Cameras (registry) ----------

class CameraCreateBody(BaseModel):
    name: str


@app.get("/api/cameras")
def get_cameras(user=Depends(auth.get_current_user)):
    cameras = db.list_cameras()
    for c in cameras:
        c["running"] = c["id"] in engines
        c["mode"] = type(engines[c["id"]]).__name__ if c["id"] in engines else None
    return {"cameras": cameras}


@app.post("/api/cameras")
def add_camera(body: CameraCreateBody, user=Depends(auth.get_current_user), _rl=Depends(api_rate_limit)):
    camera_id = db.create_camera(body.name)
    return {"id": camera_id}


@app.delete("/api/cameras/{camera_id}")
def remove_camera(camera_id: str, user=Depends(auth.get_current_user)):
    if camera_id in engines:
        raise HTTPException(400, "Stop this camera before deleting it.")
    db.delete_camera(camera_id)
    return {"status": "ok"}


# ---------- Camera control (pull mode) ----------

class CameraStartBody(BaseModel):
    source: str  # "0" for first webcam, an RTSP url, or a video file path


@app.post("/api/cameras/{camera_id}/start")
def camera_start(camera_id: str, body: CameraStartBody, user=Depends(auth.get_current_user), _rl=Depends(api_rate_limit)):
    if camera_id in engines:
        raise HTTPException(400, "Camera already running. Stop it first.")
    if not db.get_camera(camera_id):
        raise HTTPException(404, f"Unknown camera '{camera_id}'.")
    source = int(body.source) if body.source.isdigit() else body.source
    engine = DetectionEngine(camera_id, source, on_alert=on_alert)
    engine.start()
    engines[camera_id] = engine
    return {"status": "started", "camera_id": camera_id, "source": body.source}


@app.post("/api/cameras/{camera_id}/stop")
def camera_stop(camera_id: str, user=Depends(auth.get_current_user)):
    engine = _get_engine_or_404(camera_id)
    engine.stop()
    del engines[camera_id]
    return {"status": "stopped"}


@app.get("/api/cameras/{camera_id}/snapshot")
def camera_snapshot(camera_id: str, user=Depends(auth.get_current_user)):
    engine = _get_engine_or_404(camera_id)
    frame = engine.get_latest_frame()
    if frame is None:
        raise HTTPException(404, "No frame available yet.")
    ok, buf = cv2.imencode(".jpg", frame)
    if not ok:
        raise HTTPException(500, "Could not encode frame.")
    return Response(content=buf.tobytes(), media_type="image/jpeg")


# ---------- Browser-camera mode (for backends with no physical camera, e.g. Codespaces/cloud) ----------

@app.post("/api/cameras/{camera_id}/browser/start")
def browser_camera_start(camera_id: str, user=Depends(auth.get_current_user), _rl=Depends(api_rate_limit)):
    if camera_id in engines:
        raise HTTPException(400, "Camera already running. Stop it first.")
    if not db.get_camera(camera_id):
        raise HTTPException(404, f"Unknown camera '{camera_id}'.")
    engines[camera_id] = BrowserDetectionEngine(camera_id, on_alert=on_alert)
    return {"status": "started", "camera_id": camera_id, "mode": "browser"}


@app.post("/api/cameras/{camera_id}/browser/frame")
async def browser_camera_frame(camera_id: str, file: UploadFile = File(...), user=Depends(auth.get_current_user)):
    engine = engines.get(camera_id)
    if engine is None or not isinstance(engine, BrowserDetectionEngine):
        raise HTTPException(400, f"Browser camera mode is not active for '{camera_id}'. Call .../browser/start first.")
    data = await file.read()
    arr = np.frombuffer(data, dtype=np.uint8)
    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if frame is None:
        raise HTTPException(400, "Could not decode frame.")
    engine.submit_frame(frame)
    return {"status": "ok"}


# ---------- Events / search ----------

@app.get("/api/events")
def get_events(
    q: Optional[str] = None,
    camera_id: Optional[str] = None,
    limit: int = 100,
    user=Depends(auth.get_current_user),
    _rl=Depends(api_rate_limit),
):
    """List events, optionally filtered by a natural-language query like
    'show me people at the driveway after 10pm', and/or by camera."""
    if q:
        parsed = nlquery.parse(q)
        filters = nlquery.filters_to_event_query(parsed)
        events = db.list_events(limit=limit, camera_id=camera_id, **filters)
    else:
        events = db.list_events(limit=limit, camera_id=camera_id)
    return {"events": events}


@app.get("/api/events/{event_id}/clip")
def get_clip(event_id: int, user=Depends(auth.get_current_user)):
    event = db.get_event(event_id)
    if not event or not event.get("clip_path") or not os.path.exists(event["clip_path"]):
        raise HTTPException(404, "Clip not found.")
    return FileResponse(event["clip_path"], media_type="video/mp4")


@app.get("/api/events/{event_id}/thumbnail")
def get_thumbnail(event_id: int, user=Depends(auth.get_current_user)):
    event = db.get_event(event_id)
    if not event or not event.get("thumbnail_path") or not os.path.exists(event["thumbnail_path"]):
        raise HTTPException(404, "Thumbnail not found.")
    return FileResponse(event["thumbnail_path"], media_type="image/jpeg")


# ---------- Zones ----------

class ZoneBody(BaseModel):
    name: str
    x1: float
    y1: float
    x2: float
    y2: float


@app.get("/api/cameras/{camera_id}/zones")
def get_zones(camera_id: str, user=Depends(auth.get_current_user)):
    return {"zones": db.list_zones(camera_id=camera_id)}


@app.post("/api/cameras/{camera_id}/zones")
def set_zone(camera_id: str, body: ZoneBody, user=Depends(auth.get_current_user)):
    if not db.get_camera(camera_id):
        raise HTTPException(404, f"Unknown camera '{camera_id}'.")
    db.upsert_zone(camera_id, body.name, body.x1, body.y1, body.x2, body.y2)
    return {"status": "ok"}


@app.delete("/api/cameras/{camera_id}/zones/{name}")
def remove_zone(camera_id: str, name: str, user=Depends(auth.get_current_user)):
    if name == "default":
        raise HTTPException(400, "The default (whole-frame) zone can't be deleted.")
    db.delete_zone(camera_id, name)
    return {"status": "ok"}


# ---------- Alert rules ----------

class RuleBody(BaseModel):
    text: str
    camera_id: Optional[str] = None  # omit/None = applies to every camera


@app.post("/api/rules")
def create_rule(body: RuleBody, user=Depends(auth.get_current_user), _rl=Depends(api_rate_limit)):
    parsed = nlquery.parse(body.text)
    rule_id = db.create_rule(
        rule_text=body.text,
        object_class=parsed.get("object_class"),
        zone=parsed.get("zone"),
        time_start=parsed.get("time_start"),
        time_end=parsed.get("time_end"),
        min_dwell_seconds=parsed.get("min_dwell_seconds"),
        camera_id=body.camera_id,
    )
    return {"id": rule_id, "parsed": parsed}


@app.get("/api/rules")
def get_rules(camera_id: Optional[str] = None, user=Depends(auth.get_current_user)):
    return {"rules": db.list_rules(camera_id=camera_id, active_only=False)}


@app.delete("/api/rules/{rule_id}")
def remove_rule(rule_id: int, user=Depends(auth.get_current_user)):
    db.delete_rule(rule_id)
    return {"status": "ok"}


@app.get("/api/alerts")
def get_alerts(user=Depends(auth.get_current_user)):
    return {"alerts": recent_alerts}


@app.get("/api/health")
def health():
    return {"status": "ok", "cameras_running": list(engines.keys()), "push_enabled": push.is_enabled()}


# ---------- Push notifications ----------

class DeviceTokenBody(BaseModel):
    token: str


@app.post("/api/push/register")
def register_push_token(body: DeviceTokenBody, user=Depends(auth.get_current_user)):
    db.register_device_token(body.token)
    return {"status": "ok"}


@app.delete("/api/push/register")
def unregister_push_token(body: DeviceTokenBody, user=Depends(auth.get_current_user)):
    db.remove_device_token(body.token)
    return {"status": "ok"}
