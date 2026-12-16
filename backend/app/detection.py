"""
Detection engine: runs YOLO object detection on incoming frames, tracks each
object with simple IoU matching across frames, and when an object's presence
ends, writes a structured event (+ thumbnail + short clip) to the database.

Multi-camera: each camera gets its own engine instance (its own tracks, its
own video source/frame feed), but all engines share ONE loaded YOLO model
(see get_shared_model) — loading a separate model per camera would multiply
memory use for no benefit, which matters a lot on a small/cheap server.
Inference calls are serialized with a lock since the underlying model isn't
guaranteed thread-safe for concurrent calls.

Two ways frames get in:
  - DetectionEngine (pull mode): the backend itself opens a video source
    (webcam index, RTSP URL, or video file) via OpenCV and reads frames in a
    background thread. Good when the backend runs on the same machine/network
    as the camera (a Raspberry Pi, a local PC with a webcam, a real IP camera).
  - BrowserDetectionEngine (push mode): frames arrive one at a time via an API
    call — from a browser's getUserMedia capture, or a Raspberry Pi push
    client. Good when the backend has no physical camera of its own (a cloud
    container, a GitHub Codespace, a cheap VPS).

Both share the same tracking/event logic via BaseDetectionEngine.
"""
import os
import time
import threading
import uuid
from datetime import datetime, timezone

import cv2

from . import db, nlquery

CLIPS_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "clips")
THUMBS_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "thumbnails")
os.makedirs(CLIPS_DIR, exist_ok=True)
os.makedirs(THUMBS_DIR, exist_ok=True)

# COCO classes we care about for a security camera
RELEVANT_CLASSES = {
    "person", "car", "truck", "bicycle", "motorcycle", "dog", "cat", "bird", "bus",
}

CONFIDENCE_THRESHOLD = 0.45
TRACK_TIMEOUT_SECONDS = 2.5  # if an object isn't seen for this long, close its track
IOU_MATCH_THRESHOLD = 0.3
DETECT_EVERY_N_FRAMES = 2  # run the model every Nth frame for speed (pull mode only)

_shared_model = None
_model_load_lock = threading.Lock()
_inference_lock = threading.Lock()


def get_shared_model():
    """One YOLO model instance, shared across every camera's engine."""
    global _shared_model
    if _shared_model is None:
        with _model_load_lock:
            if _shared_model is None:
                from ultralytics import YOLO
                _shared_model = YOLO("yolov8n.pt")
    return _shared_model


def iou(box_a, box_b):
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b
    inter_x1, inter_y1 = max(ax1, bx1), max(ay1, by1)
    inter_x2, inter_y2 = min(ax2, bx2), min(ay2, by2)
    inter_w, inter_h = max(0, inter_x2 - inter_x1), max(0, inter_y2 - inter_y1)
    inter_area = inter_w * inter_h
    area_a = (ax2 - ax1) * (ay2 - ay1)
    area_b = (bx2 - bx1) * (by2 - by1)
    union = area_a + area_b - inter_area
    return inter_area / union if union > 0 else 0


def bbox_center(box):
    x1, y1, x2, y2 = box
    return ((x1 + x2) / 2, (y1 + y2) / 2)


def zone_for_point(point, frame_w, frame_h, zones):
    px, py = point[0] / frame_w, point[1] / frame_h
    # prefer the most specific (smallest area) matching zone, skip "default"
    best = None
    best_area = None
    for z in zones:
        if z["name"] == "default":
            continue
        if z["x1"] <= px <= z["x2"] and z["y1"] <= py <= z["y2"]:
            area = (z["x2"] - z["x1"]) * (z["y2"] - z["y1"])
            if best_area is None or area < best_area:
                best, best_area = z["name"], area
    return best or "default"


class Track:
    def __init__(self, track_id, camera_id, object_class, bbox, frame, zone):
        self.id = track_id
        self.camera_id = camera_id
        self.object_class = object_class
        self.bbox = bbox
        self.zone = zone
        self.first_seen = time.time()
        self.last_seen = time.time()
        self.first_seen_iso = datetime.now(timezone.utc).isoformat()
        self.best_confidence = 0.0
        self.thumbnail_saved = False
        clip_path = os.path.join(CLIPS_DIR, f"{track_id}.mp4")
        self.clip_path = clip_path
        h, w = frame.shape[:2]
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        self.writer = cv2.VideoWriter(clip_path, fourcc, 10.0, (w, h))

    def update(self, bbox, frame, confidence):
        self.bbox = bbox
        self.last_seen = time.time()
        self.best_confidence = max(self.best_confidence, confidence)
        if not self.thumbnail_saved:
            x1, y1, x2, y2 = [int(v) for v in bbox]
            crop = frame[max(y1, 0):max(y2, 1), max(x1, 0):max(x2, 1)]
            if crop.size > 0:
                cv2.imwrite(os.path.join(THUMBS_DIR, f"{self.id}.jpg"), crop)
                self.thumbnail_saved = True
        self.writer.write(frame)

    def close(self):
        self.writer.release()
        dwell_seconds = self.last_seen - self.first_seen
        thumb_path = os.path.join(THUMBS_DIR, f"{self.id}.jpg")
        event_id = db.insert_event(
            camera_id=self.camera_id,
            timestamp=self.first_seen_iso,
            object_class=self.object_class,
            confidence=round(self.best_confidence, 3),
            zone=self.zone,
            bbox=[round(v, 1) for v in self.bbox],
            thumbnail_path=thumb_path if os.path.exists(thumb_path) else None,
            clip_path=self.clip_path,
            caption=f"{self.object_class} detected in {self.zone} for {dwell_seconds:.1f}s",
        )
        return event_id, dwell_seconds


class BaseDetectionEngine:
    """Shared object-tracking logic for one camera, independent of where frames come from."""

    def __init__(self, camera_id, on_alert=None):
        self.camera_id = camera_id
        self.on_alert = on_alert  # callback(event, rule) for rule matches
        self.model = None
        self.tracks = {}
        self.latest_frame = None
        self._frame_lock = threading.Lock()

    def _load_model(self):
        self.model = get_shared_model()

    def get_latest_frame(self):
        with self._frame_lock:
            return None if self.latest_frame is None else self.latest_frame.copy()

    def _set_latest_frame(self, frame):
        with self._frame_lock:
            self.latest_frame = frame

    def _detect(self, frame):
        with _inference_lock:
            results = self.model(frame, verbose=False)[0]
        detections = []
        for box in results.boxes:
            cls_name = self.model.names[int(box.cls[0])]
            conf = float(box.conf[0])
            if cls_name not in RELEVANT_CLASSES or conf < CONFIDENCE_THRESHOLD:
                continue
            xyxy = box.xyxy[0].tolist()
            detections.append((cls_name, conf, xyxy))
        return detections

    def _update_tracks(self, detections, frame, zones, w, h):
        for cls_name, conf, bbox in detections:
            best_track, best_iou = None, 0
            for t in self.tracks.values():
                if t.object_class != cls_name:
                    continue
                score = iou(t.bbox, bbox)
                if score > best_iou:
                    best_track, best_iou = t, score
            if best_track and best_iou >= IOU_MATCH_THRESHOLD:
                best_track.update(bbox, frame, conf)
            else:
                zone = zone_for_point(bbox_center(bbox), w, h, zones)
                track_id = f"evt_{uuid.uuid4().hex[:10]}"
                new_track = Track(track_id, self.camera_id, cls_name, bbox, frame, zone)
                new_track.update(bbox, frame, conf)
                self.tracks[track_id] = new_track

    def _close_stale_tracks(self):
        now = time.time()
        stale = [t for t in self.tracks.values() if now - t.last_seen > TRACK_TIMEOUT_SECONDS]
        for t in stale:
            self._finalize_track(t)
            del self.tracks[t.id]

    def _finalize_track(self, track):
        event_id, dwell_seconds = track.close()
        event = db.get_event(event_id)
        if event and self.on_alert:
            rules = db.list_rules(camera_id=self.camera_id)
            for rule in rules:
                if nlquery.rule_matches_event(rule, event, dwell_seconds):
                    self.on_alert(event, rule)

    def _process_one_frame(self, frame, run_detection=True):
        zones = db.list_zones(camera_id=self.camera_id)
        h, w = frame.shape[:2]
        if run_detection:
            detections = self._detect(frame)
            self._update_tracks(detections, frame, zones, w, h)
        self._close_stale_tracks()
        self._set_latest_frame(frame)

    def finalize_all(self):
        for t in list(self.tracks.values()):
            self._finalize_track(t)
        self.tracks = {}


class DetectionEngine(BaseDetectionEngine):
    """Pull mode: the backend opens the video source itself (webcam index, RTSP URL, file)."""

    def __init__(self, camera_id, source, on_alert=None):
        super().__init__(camera_id, on_alert=on_alert)
        self.source = source
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self):
        self._load_model()
        cap = cv2.VideoCapture(self.source)
        frame_idx = 0
        while not self._stop.is_set():
            ok, frame = cap.read()
            if not ok:
                # loop sample video files; for live sources this just ends
                if isinstance(self.source, str) and os.path.exists(self.source):
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    continue
                break
            frame_idx += 1
            self._process_one_frame(frame, run_detection=(frame_idx % DETECT_EVERY_N_FRAMES == 0))
        self.finalize_all()
        cap.release()


class BrowserDetectionEngine(BaseDetectionEngine):
    """Push mode: frames arrive one at a time from an API call (browser getUserMedia or a Pi push client)."""

    def __init__(self, camera_id, on_alert=None):
        super().__init__(camera_id, on_alert=on_alert)
        self._load_model()
        self._stop = threading.Event()
        self._janitor_thread = threading.Thread(target=self._janitor, daemon=True)
        self._janitor_thread.start()
        self._lock = threading.Lock()

    def submit_frame(self, frame):
        """Call this with a newly captured BGR frame (numpy array)."""
        with self._lock:
            self._process_one_frame(frame, run_detection=True)

    def _janitor(self):
        # Closes tracks that have gone stale even if no new frame arrives for a while
        # (e.g. the browser tab was closed without calling stop).
        while not self._stop.is_set():
            time.sleep(1.0)
            with self._lock:
                self._close_stale_tracks()

    def stop(self):
        self._stop.set()
        with self._lock:
            self.finalize_all()
