import os
from datetime import datetime
from typing import Optional, Union

import numpy as np
import cv2
from fastapi import FastAPI, Depends, HTTPException, status, Body, UploadFile, File
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import db, auth, nlquery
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

engine: Optional[Union[DetectionEngine, BrowserDetectionEngine]] = None
recent_alerts = []  # simple in-memory alert feed, most recent first


def on_alert(event, rule):
    recent_alerts.insert(0, {"event": event, "rule_text": rule["rule_text"], "triggered_at": datetime.utcnow().isoformat()})
    del recent_alerts[50:]
    # Hook point: wire this up to a real push notification / email / webhook.
    print(f"[ALERT] rule '{rule['rule_text']}' matched event {event['id']} ({event['object_class']} in {event['zone']})")


@app.on_event("startup")
def startup():
    db.init_db()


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


# ---------- Camera control ----------

class CameraStartBody(BaseModel):
    source: str  # "0" for first webcam, an RTSP url, or a video file path


@app.post("/api/camera/start")
def camera_start(body: CameraStartBody, user=Depends(auth.get_current_user), _rl=Depends(api_rate_limit)):
    global engine
    if engine is not None:
        raise HTTPException(400, "Camera already running. Stop it first.")
    source = int(body.source) if body.source.isdigit() else body.source
    engine = DetectionEngine(source, on_alert=on_alert)
    engine.start()
    return {"status": "started", "source": body.source}


@app.post("/api/camera/stop")
def camera_stop(user=Depends(auth.get_current_user)):
    global engine
    if engine is None:
        raise HTTPException(400, "Camera is not running.")
    engine.stop()
    engine = None
    return {"status": "stopped"}


@app.get("/api/camera/snapshot")
def camera_snapshot(user=Depends(auth.get_current_user)):
    if engine is None:
        raise HTTPException(400, "Camera is not running.")
    frame = engine.get_latest_frame()
    if frame is None:
        raise HTTPException(404, "No frame available yet.")
    ok, buf = cv2.imencode(".jpg", frame)
    if not ok:
        raise HTTPException(500, "Could not encode frame.")
    return app.response_class(content=buf.tobytes(), media_type="image/jpeg")


# ---------- Browser-camera mode (for backends with no physical camera, e.g. Codespaces) ----------

@app.post("/api/camera/browser/start")
def browser_camera_start(user=Depends(auth.get_current_user), _rl=Depends(api_rate_limit)):
    global engine
    if engine is not None:
        raise HTTPException(400, "Camera already running. Stop it first.")
    engine = BrowserDetectionEngine(on_alert=on_alert)
    return {"status": "started", "mode": "browser"}


@app.post("/api/camera/browser/frame")
async def browser_camera_frame(file: UploadFile = File(...), user=Depends(auth.get_current_user)):
    if engine is None or not isinstance(engine, BrowserDetectionEngine):
        raise HTTPException(400, "Browser camera mode is not active. Call /api/camera/browser/start first.")
    data = await file.read()
    arr = np.frombuffer(data, dtype=np.uint8)
    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if frame is None:
        raise HTTPException(400, "Could not decode frame.")
    engine.submit_frame(frame)
    return {"status": "ok"}


# ---------- Events / search ----------

@app.get("/api/events")
def get_events(q: Optional[str] = None, limit: int = 100, user=Depends(auth.get_current_user), _rl=Depends(api_rate_limit)):
    """List events, optionally filtered by a natural-language query like
    'show me people at the driveway after 10pm'."""
    if q:
        parsed = nlquery.parse(q)
        filters = nlquery.filters_to_event_query(parsed)
        events = db.list_events(limit=limit, **filters)
    else:
        events = db.list_events(limit=limit)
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


@app.get("/api/zones")
def get_zones(user=Depends(auth.get_current_user)):
    return {"zones": db.list_zones()}


@app.post("/api/zones")
def set_zone(body: ZoneBody, user=Depends(auth.get_current_user)):
    db.upsert_zone(body.name, body.x1, body.y1, body.x2, body.y2)
    return {"status": "ok"}


# ---------- Alert rules ----------

class RuleBody(BaseModel):
    text: str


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
    )
    return {"id": rule_id, "parsed": parsed}


@app.get("/api/rules")
def get_rules(user=Depends(auth.get_current_user)):
    return {"rules": db.list_rules()}


@app.delete("/api/rules/{rule_id}")
def remove_rule(rule_id: int, user=Depends(auth.get_current_user)):
    db.delete_rule(rule_id)
    return {"status": "ok"}


@app.get("/api/alerts")
def get_alerts(user=Depends(auth.get_current_user)):
    return {"alerts": recent_alerts}


@app.get("/api/health")
def health():
    return {"status": "ok", "camera_running": engine is not None}
