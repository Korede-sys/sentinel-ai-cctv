#!/usr/bin/env python3
"""
Sentinel AI — Raspberry Pi push client.

Turns a Pi + camera module into a Sentinel AI camera by capturing frames and
pushing them to the backend's browser-ingest API over the internet — the
same mechanism the web app's "Use my camera (browser)" button uses. This
means the Pi never needs to be on the same network as the backend, and the
backend never needs to reach into your home network (which usually isn't
possible anyway, behind a router/firewall/NAT).

Usage:
    1. Edit the CONFIG section below (or set the matching environment
       variables) with your backend's URL and owner password.
    2. Run: python3 pi_push_client.py
    3. For a permanent setup, install it as a systemd service — see
       sentinel-pi.service and the README in this folder.

Requires: pip install opencv-python-headless requests
(On Raspberry Pi OS, the picamera2 path below is used automatically if
installed and a USB webcam isn't explicitly requested — see CAMERA_SOURCE.)
"""
import os
import sys
import time
import logging

import requests
import cv2

# ---------------- CONFIG ----------------
# Prefer environment variables in production (don't hardcode your password in
# a file that might end up in git). These are the fallback defaults.
BACKEND_URL = os.environ.get("SENTINEL_BACKEND_URL", "https://your-backend-url-here")
OWNER_PASSWORD = os.environ.get("SENTINEL_OWNER_PASSWORD", "")
# "0" = first USB webcam via OpenCV, "picamera2" = the Pi's own camera module,
# or an RTSP/video path OpenCV can open.
CAMERA_SOURCE = os.environ.get("SENTINEL_CAMERA_SOURCE", "picamera2")
FRAME_INTERVAL_SECONDS = float(os.environ.get("SENTINEL_FRAME_INTERVAL", "0.7"))
JPEG_QUALITY = int(os.environ.get("SENTINEL_JPEG_QUALITY", "80"))
# -----------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("sentinel-pi")


class FrameSource:
    """Wraps either OpenCV VideoCapture or Raspberry Pi's picamera2 behind one interface."""

    def __init__(self, source):
        self.use_picamera2 = (source == "picamera2")
        self.cap = None
        self.picam = None
        if self.use_picamera2:
            try:
                from picamera2 import Picamera2
                self.picam = Picamera2()
                config = self.picam.create_video_configuration(main={"size": (960, 540), "format": "BGR888"})
                self.picam.configure(config)
                self.picam.start()
                time.sleep(1)  # let auto-exposure settle
                log.info("Using picamera2 (Raspberry Pi camera module)")
            except ImportError:
                log.warning("picamera2 not available, falling back to OpenCV webcam index 0")
                self.use_picamera2 = False
                self.cap = cv2.VideoCapture(0)
        else:
            cam_index = int(source) if source.isdigit() else source
            self.cap = cv2.VideoCapture(cam_index)
            log.info(f"Using OpenCV capture on source: {source}")

    def read(self):
        if self.use_picamera2:
            frame = self.picam.capture_array()
            # picamera2 gives RGB by default depending on format; BGR888 config above
            # already matches OpenCV's expected channel order.
            return True, frame
        return self.cap.read()

    def release(self):
        if self.use_picamera2 and self.picam:
            self.picam.stop()
        elif self.cap:
            self.cap.release()


def login(session, backend_url, password):
    resp = session.post(f"{backend_url}/api/auth/login", json={"password": password}, timeout=10)
    resp.raise_for_status()
    return resp.json()["access_token"]


def start_browser_camera(session, backend_url, token):
    headers = {"Authorization": f"Bearer {token}"}
    resp = session.post(f"{backend_url}/api/camera/browser/start", headers=headers, timeout=10)
    if resp.status_code == 400 and "already running" in resp.text:
        log.info("Camera session already running on the backend, continuing.")
        return
    resp.raise_for_status()


def send_frame(session, backend_url, token, frame):
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        return
    headers = {"Authorization": f"Bearer {token}"}
    files = {"file": ("frame.jpg", buf.tobytes(), "image/jpeg")}
    session.post(f"{backend_url}/api/camera/browser/frame", headers=headers, files=files, timeout=10)


def run():
    if not OWNER_PASSWORD:
        log.error("SENTINEL_OWNER_PASSWORD is not set. Set it as an environment variable before running.")
        sys.exit(1)
    if "your-backend-url-here" in BACKEND_URL:
        log.error("SENTINEL_BACKEND_URL is not configured. Set it to your backend's URL.")
        sys.exit(1)

    session = requests.Session()
    source = FrameSource(CAMERA_SOURCE)
    token = None

    while True:
        try:
            if token is None:
                log.info(f"Logging in to {BACKEND_URL} ...")
                token = login(session, BACKEND_URL, OWNER_PASSWORD)
                start_browser_camera(session, BACKEND_URL, token)
                log.info("Connected. Streaming frames...")

            ok, frame = source.read()
            if not ok or frame is None:
                log.warning("Failed to read a frame from the camera, retrying...")
                time.sleep(1)
                continue

            send_frame(session, BACKEND_URL, token, frame)
            time.sleep(FRAME_INTERVAL_SECONDS)

        except requests.exceptions.HTTPError as e:
            if e.response is not None and e.response.status_code == 401:
                log.warning("Session expired, logging in again...")
                token = None
            else:
                log.error(f"HTTP error: {e}. Retrying in 5s...")
                time.sleep(5)
        except requests.exceptions.RequestException as e:
            log.error(f"Network error talking to backend: {e}. Retrying in 5s...")
            token = None
            time.sleep(5)
        except KeyboardInterrupt:
            log.info("Stopping (Ctrl+C).")
            break
        except Exception as e:
            log.error(f"Unexpected error: {e}. Retrying in 5s...")
            time.sleep(5)

    source.release()


if __name__ == "__main__":
    run()
