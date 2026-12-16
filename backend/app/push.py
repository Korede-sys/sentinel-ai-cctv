"""
Push notifications via Firebase Cloud Messaging (FCM).

Set one of these environment variables to turn this on:
  - FIREBASE_SERVICE_ACCOUNT_JSON: the *contents* of your Firebase service
    account key file, as a single JSON string.
  - FIREBASE_SERVICE_ACCOUNT_PATH: a file path to that service account key
    file on disk.

Where to get a service account key: Firebase console -> Project settings ->
Service accounts -> "Generate new private key". Keep this file secret (it's
an admin credential for your whole Firebase project) — never commit it to
git or put it in the frontend.

If neither variable is set, push notifications are silently disabled: alerts
still show up in the in-app "Recent alerts" feed, they just won't also ping
your phone.
"""
import json
import os
import threading

from . import db

_app = None
_init_lock = threading.Lock()
_enabled = None  # None = not checked yet, True/False once we know


def _get_app():
    """Lazily initializes the Firebase Admin SDK app. Returns None if not configured."""
    global _app, _enabled
    if _enabled is False:
        return None
    if _app is not None:
        return _app
    with _init_lock:
        if _app is not None:
            return _app
        try:
            import firebase_admin
            from firebase_admin import credentials
        except ImportError:
            print("[push] firebase-admin is not installed; push notifications disabled. "
                  "Run: pip install firebase-admin")
            _enabled = False
            return None

        cred = None
        raw_json = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON")
        path = os.environ.get("FIREBASE_SERVICE_ACCOUNT_PATH")
        try:
            if raw_json:
                cred = credentials.Certificate(json.loads(raw_json))
            elif path:
                cred = credentials.Certificate(path)
        except Exception as e:
            print(f"[push] Could not load Firebase credentials: {e}")
            _enabled = False
            return None

        if cred is None:
            # Not configured — this is a normal/expected state, not an error.
            _enabled = False
            return None

        _app = firebase_admin.initialize_app(cred)
        _enabled = True
        print("[push] Firebase push notifications enabled.")
        return _app


def is_enabled():
    _get_app()
    return bool(_enabled)


def send_alert_push(title, body, data=None):
    """Sends a push notification to every registered device. Prunes tokens
    that Firebase reports as no-longer-valid (app uninstalled, etc.)."""
    app = _get_app()
    if app is None:
        return

    from firebase_admin import messaging

    tokens = db.list_device_tokens()
    if not tokens:
        return

    for token in tokens:
        message = messaging.Message(
            notification=messaging.Notification(title=title, body=body),
            data={k: str(v) for k, v in (data or {}).items()},
            token=token,
        )
        try:
            messaging.send(message)
        except messaging.UnregisteredError:
            db.remove_device_token(token)
        except Exception as e:
            print(f"[push] Failed to send to a device: {e}")
