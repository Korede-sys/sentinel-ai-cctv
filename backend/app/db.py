"""SQLite storage layer for cameras, detection events, zones, and alert rules."""
import sqlite3
import json
import os
import uuid
from contextlib import contextmanager
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "cctv.db")
DB_PATH = os.path.abspath(DB_PATH)

DEFAULT_CAMERA_ID = "default"

SCHEMA = """
CREATE TABLE IF NOT EXISTS cameras (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id TEXT NOT NULL DEFAULT 'default',
    timestamp TEXT NOT NULL,
    object_class TEXT NOT NULL,
    confidence REAL NOT NULL,
    zone TEXT,
    bbox TEXT,
    thumbnail_path TEXT,
    clip_path TEXT,
    caption TEXT
);

CREATE TABLE IF NOT EXISTS zones (
    camera_id TEXT NOT NULL DEFAULT 'default',
    name TEXT NOT NULL,
    x1 REAL NOT NULL,
    y1 REAL NOT NULL,
    x2 REAL NOT NULL,
    y2 REAL NOT NULL,
    PRIMARY KEY (camera_id, name)
);

CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id TEXT,
    rule_text TEXT NOT NULL,
    object_class TEXT,
    zone TEXT,
    time_start TEXT,
    time_end TEXT,
    min_dwell_seconds INTEGER,
    active INTEGER DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS device_tokens (
    token TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_timestamp ON events(timestamp);
CREATE INDEX IF NOT EXISTS idx_events_object_class ON events(object_class);
CREATE INDEX IF NOT EXISTS idx_events_camera ON events(camera_id);
"""


@contextmanager
def get_conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _column_exists(conn, table, column):
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r["name"] == column for r in rows)


def _migrate_legacy_schema(conn):
    """Adds camera_id columns to tables created by pre-multi-camera versions of this app."""
    if not _column_exists(conn, "events", "camera_id"):
        conn.execute("ALTER TABLE events ADD COLUMN camera_id TEXT NOT NULL DEFAULT 'default'")
    if not _column_exists(conn, "rules", "camera_id"):
        conn.execute("ALTER TABLE rules ADD COLUMN camera_id TEXT")
    # zones used to be keyed by name alone; if so, rebuild with the composite key.
    zone_cols = conn.execute("PRAGMA table_info(zones)").fetchall()
    if zone_cols and not _column_exists(conn, "zones", "camera_id"):
        conn.execute("ALTER TABLE zones RENAME TO zones_old")
        conn.execute("""CREATE TABLE zones (
            camera_id TEXT NOT NULL DEFAULT 'default', name TEXT NOT NULL,
            x1 REAL NOT NULL, y1 REAL NOT NULL, x2 REAL NOT NULL, y2 REAL NOT NULL,
            PRIMARY KEY (camera_id, name))""")
        conn.execute("""INSERT INTO zones (camera_id, name, x1, y1, x2, y2)
                        SELECT 'default', name, x1, y1, x2, y2 FROM zones_old""")
        conn.execute("DROP TABLE zones_old")


def init_db():
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        _migrate_legacy_schema(conn)
        # a default camera always exists so the single-camera flows (and anyone
        # upgrading from the earlier single-camera version) keep working
        conn.execute(
            "INSERT OR IGNORE INTO cameras (id, name, created_at) VALUES (?,?,?)",
            (DEFAULT_CAMERA_ID, "Default camera", datetime.utcnow().isoformat()),
        )
        conn.execute(
            "INSERT OR IGNORE INTO zones (camera_id, name, x1, y1, x2, y2) VALUES (?,?,?,?,?,?)",
            (DEFAULT_CAMERA_ID, "default", 0.0, 0.0, 1.0, 1.0),
        )


# ---------------- Cameras ----------------

def create_camera(name):
    camera_id = f"cam_{uuid.uuid4().hex[:10]}"
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO cameras (id, name, created_at) VALUES (?,?,?)",
            (camera_id, name, datetime.utcnow().isoformat()),
        )
        conn.execute(
            "INSERT OR IGNORE INTO zones (camera_id, name, x1, y1, x2, y2) VALUES (?,?,?,?,?,?)",
            (camera_id, "default", 0.0, 0.0, 1.0, 1.0),
        )
    return camera_id


def list_cameras():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM cameras ORDER BY created_at ASC").fetchall()
        return [dict(r) for r in rows]


def get_camera(camera_id):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM cameras WHERE id = ?", (camera_id,)).fetchone()
        return dict(row) if row else None


def delete_camera(camera_id):
    with get_conn() as conn:
        conn.execute("DELETE FROM cameras WHERE id = ?", (camera_id,))
        conn.execute("DELETE FROM zones WHERE camera_id = ?", (camera_id,))
        conn.execute("DELETE FROM rules WHERE camera_id = ?", (camera_id,))
        # events are kept for history even if the camera is removed


# ---------------- Events ----------------

def insert_event(camera_id, timestamp, object_class, confidence, zone, bbox, thumbnail_path, clip_path, caption=None):
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO events
               (camera_id, timestamp, object_class, confidence, zone, bbox, thumbnail_path, clip_path, caption)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (camera_id, timestamp, object_class, confidence, zone, json.dumps(bbox), thumbnail_path, clip_path, caption),
        )
        return cur.lastrowid


def list_events(limit=200, camera_id=None, object_class=None, zone=None, start=None, end=None):
    query = "SELECT * FROM events WHERE 1=1"
    params = []
    if camera_id:
        query += " AND camera_id = ?"
        params.append(camera_id)
    if object_class:
        query += " AND object_class = ?"
        params.append(object_class)
    if zone:
        query += " AND zone = ?"
        params.append(zone)
    if start:
        query += " AND timestamp >= ?"
        params.append(start)
    if end:
        query += " AND timestamp <= ?"
        params.append(end)
    query += " ORDER BY timestamp DESC LIMIT ?"
    params.append(limit)
    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


def get_event(event_id):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        return dict(row) if row else None


# ---------------- Zones ----------------

def upsert_zone(camera_id, name, x1, y1, x2, y2):
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO zones (camera_id, name, x1, y1, x2, y2) VALUES (?,?,?,?,?,?)
               ON CONFLICT(camera_id, name) DO UPDATE SET x1=excluded.x1, y1=excluded.y1, x2=excluded.x2, y2=excluded.y2""",
            (camera_id, name, x1, y1, x2, y2),
        )


def list_zones(camera_id=DEFAULT_CAMERA_ID):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM zones WHERE camera_id = ?", (camera_id,)).fetchall()
        return [dict(r) for r in rows]


def delete_zone(camera_id, name):
    with get_conn() as conn:
        conn.execute("DELETE FROM zones WHERE camera_id = ? AND name = ?", (camera_id, name))


# ---------------- Rules ----------------
# camera_id = NULL means the rule applies across all cameras.

def create_rule(rule_text, object_class, zone, time_start, time_end, min_dwell_seconds, camera_id=None):
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO rules
               (camera_id, rule_text, object_class, zone, time_start, time_end, min_dwell_seconds, active, created_at)
               VALUES (?,?,?,?,?,?,?,1,?)""",
            (camera_id, rule_text, object_class, zone, time_start, time_end, min_dwell_seconds, datetime.utcnow().isoformat()),
        )
        return cur.lastrowid


def list_rules(camera_id=None, active_only=True):
    """With camera_id set, returns rules scoped to that camera PLUS rules with no camera_id (apply to all)."""
    query = "SELECT * FROM rules WHERE 1=1"
    params = []
    if active_only:
        query += " AND active = 1"
    if camera_id is not None:
        query += " AND (camera_id = ? OR camera_id IS NULL)"
        params.append(camera_id)
    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


def delete_rule(rule_id):
    with get_conn() as conn:
        conn.execute("UPDATE rules SET active = 0 WHERE id = ?", (rule_id,))


# ---------------- Device tokens (push notifications) ----------------
# Single-owner system, so every registered device gets every alert.

def register_device_token(token):
    with get_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO device_tokens (token, created_at) VALUES (?,?)",
            (token, datetime.utcnow().isoformat()),
        )


def list_device_tokens():
    with get_conn() as conn:
        rows = conn.execute("SELECT token FROM device_tokens").fetchall()
        return [r["token"] for r in rows]


def remove_device_token(token):
    with get_conn() as conn:
        conn.execute("DELETE FROM device_tokens WHERE token = ?", (token,))
