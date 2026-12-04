"""
Natural language -> structured filters, for both search queries and alert rules.

Tries the LLM (if configured) first for maximum flexibility, then falls back
to a dependency-free heuristic parser so the product always works.
"""
import re
from datetime import datetime, timedelta

from . import db, llm

OBJECT_WORDS = {
    "person": ["person", "someone", "somebody", "human", "man", "woman", "people", "intruder"],
    "car": ["car", "vehicle", "sedan"],
    "truck": ["truck", "van"],
    "bicycle": ["bicycle", "bike", "cyclist"],
    "motorcycle": ["motorcycle", "motorbike"],
    "dog": ["dog", "puppy"],
    "cat": ["cat", "kitten"],
    "bird": ["bird"],
    "bus": ["bus"],
}

TIME_PHRASES = {
    "night": ("20:00", "06:00"),
    "tonight": ("20:00", "06:00"),
    "last night": ("20:00", "06:00"),
    "morning": ("05:00", "11:59"),
    "this morning": ("05:00", "11:59"),
    "afternoon": ("12:00", "17:00"),
    "evening": ("17:00", "20:00"),
    "midnight": ("23:00", "01:00"),
}

LINGER_WORDS = ["linger", "loiter", "stay", "stand around", "hang around", "wait"]


def _match_object_class(text):
    text_l = text.lower()
    for obj_class, words in OBJECT_WORDS.items():
        for w in words:
            if w in text_l:
                return obj_class
    return None


def _match_zone(text, known_zones):
    text_l = text.lower()
    for z in known_zones:
        if z.lower() in text_l:
            return z
    return None


def _match_time_window(text):
    text_l = text.lower()
    for phrase, window in TIME_PHRASES.items():
        if phrase in text_l:
            return window
    m = re.search(r"after\s+(\d{1,2})\s*(am|pm)?", text_l)
    if m:
        hour = int(m.group(1))
        if m.group(2) == "pm" and hour != 12:
            hour += 12
        return (f"{hour:02d}:00", "23:59")
    m = re.search(r"before\s+(\d{1,2})\s*(am|pm)?", text_l)
    if m:
        hour = int(m.group(1))
        if m.group(2) == "pm" and hour != 12:
            hour += 12
        return ("00:00", f"{hour:02d}:00")
    m = re.search(r"between\s+(\d{1,2})\s*(am|pm)?\s+and\s+(\d{1,2})\s*(am|pm)?", text_l)
    if m:
        h1, mer1, h2, mer2 = int(m.group(1)), m.group(2), int(m.group(3)), m.group(4)
        if mer1 == "pm" and h1 != 12:
            h1 += 12
        if mer2 == "pm" and h2 != 12:
            h2 += 12
        return (f"{h1:02d}:00", f"{h2:02d}:00")
    return (None, None)


def _match_relative_days(text):
    text_l = text.lower()
    if "today" in text_l:
        return 0
    if "yesterday" in text_l:
        return 1
    if "last week" in text_l:
        return 7
    m = re.search(r"last\s+(\d+)\s+days?", text_l)
    if m:
        return int(m.group(1))
    return None


def _heuristic_parse(text, known_zones):
    object_class = _match_object_class(text)
    zone = _match_zone(text, known_zones)
    time_start, time_end = _match_time_window(text)
    relative_days = _match_relative_days(text)
    min_dwell = 15 if any(w in text.lower() for w in LINGER_WORDS) else None
    return {
        "object_class": object_class,
        "zone": zone,
        "time_start": time_start,
        "time_end": time_end,
        "relative_days": relative_days,
        "min_dwell_seconds": min_dwell,
        "keywords": [],
    }


def parse(text):
    """Parse either a search query or an alert-rule description into structured filters."""
    known_zones = [z["name"] for z in db.list_zones()]
    result = llm.parse_with_llm(text, known_zones)
    if result is None:
        result = _heuristic_parse(text, known_zones)
    return result


def filters_to_event_query(parsed):
    """Turn parsed filters into the start/end ISO timestamps + object_class/zone the DB layer expects."""
    start = end = None
    if parsed.get("relative_days") is not None:
        days = parsed["relative_days"]
        day = (datetime.utcnow() - timedelta(days=days)).date()
        start = datetime.combine(day, datetime.min.time()).isoformat()
        end = datetime.combine(day, datetime.max.time()).isoformat()
    return {
        "object_class": parsed.get("object_class"),
        "zone": parsed.get("zone"),
        "start": start,
        "end": end,
    }


def rule_matches_event(rule, event, dwell_seconds=0):
    """Check whether a structured alert rule matches a freshly detected event."""
    if rule.get("object_class") and rule["object_class"] != event["object_class"]:
        return False
    if rule.get("zone") and rule["zone"] != event["zone"]:
        return False
    if rule.get("time_start") and rule.get("time_end"):
        ev_time = datetime.fromisoformat(event["timestamp"]).strftime("%H:%M")
        ts, te = rule["time_start"], rule["time_end"]
        if ts <= te:
            if not (ts <= ev_time <= te):
                return False
        else:  # window crosses midnight
            if not (ev_time >= ts or ev_time <= te):
                return False
    if rule.get("min_dwell_seconds") and dwell_seconds < rule["min_dwell_seconds"]:
        return False
    return True
