"""SQLite storage layer for detection events, zones, and alert rules."""
import sqlite3
import json
import os
from contextlib import contextmanager
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "cctv.db")
DB_PATH = os.path.abspath(DB_PATH)

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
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
    name TEXT PRIMARY KEY,
    x1 REAL NOT NULL,
    y1 REAL NOT NULL,
    x2 REAL NOT NULL,
    y2 REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_text TEXT NOT NULL,
    object_class TEXT,
    zone TEXT,
    time_start TEXT,
    time_end TEXT,
    min_dwell_seconds INTEGER,
    active INTEGER DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_timestamp ON events(timestamp);
CREATE INDEX IF NOT EXISTS idx_events_object_class ON events(object_class);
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


def init_db():
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        # default zone = whole frame
        conn.execute(
            "INSERT OR IGNORE INTO zones (name, x1, y1, x2, y2) VALUES (?,?,?,?,?)",
            ("default", 0.0, 0.0, 1.0, 1.0),
        )


def insert_event(timestamp, object_class, confidence, zone, bbox, thumbnail_path, clip_path, caption=None):
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO events
               (timestamp, object_class, confidence, zone, bbox, thumbnail_path, clip_path, caption)
               VALUES (?,?,?,?,?,?,?,?)""",
            (timestamp, object_class, confidence, zone, json.dumps(bbox), thumbnail_path, clip_path, caption),
        )
        return cur.lastrowid


def list_events(limit=200, object_class=None, zone=None, start=None, end=None):
    query = "SELECT * FROM events WHERE 1=1"
    params = []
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


def upsert_zone(name, x1, y1, x2, y2):
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO zones (name, x1, y1, x2, y2) VALUES (?,?,?,?,?)
               ON CONFLICT(name) DO UPDATE SET x1=excluded.x1, y1=excluded.y1, x2=excluded.x2, y2=excluded.y2""",
            (name, x1, y1, x2, y2),
        )


def list_zones():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM zones").fetchall()
        return [dict(r) for r in rows]


def create_rule(rule_text, object_class, zone, time_start, time_end, min_dwell_seconds):
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO rules
               (rule_text, object_class, zone, time_start, time_end, min_dwell_seconds, active, created_at)
               VALUES (?,?,?,?,?,?,1,?)""",
            (rule_text, object_class, zone, time_start, time_end, min_dwell_seconds, datetime.utcnow().isoformat()),
        )
        return cur.lastrowid


def list_rules(active_only=True):
    with get_conn() as conn:
        if active_only:
            rows = conn.execute("SELECT * FROM rules WHERE active = 1").fetchall()
        else:
            rows = conn.execute("SELECT * FROM rules").fetchall()
        return [dict(r) for r in rows]


def delete_rule(rule_id):
    with get_conn() as conn:
        conn.execute("UPDATE rules SET active = 0 WHERE id = ?", (rule_id,))
