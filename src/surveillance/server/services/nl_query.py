"""
src/surveillance/server/services/nl_query.py - structured natural-language search.

Turns a phrase like "red car after 9pm on cam2" into parameterized SQL filters
over the existing ``segments`` metadata table (object_classes, dominant_color,
scene_type, time_of_day, camera_id, timestamp, person/vehicle counts).

Deliberately deterministic: a rules parser over the controlled vocabulary the
pipeline itself writes. No LLM, no network, no model download; it works on the
slim install and gives the same answer every time. Free text that the parser
does not recognize degrades to a LIKE match instead of erroring, and EVERY
value reaches SQLite as a bound parameter, never by string concatenation.

Author: Bloodawn (KheivenD), 2026-08-16 (R5 TASK 5.4).
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, timedelta
from typing import Any

# Controlled vocabulary. Keys are the words a person types; values are what the
# pipeline writes into the DB columns.
_CLASS_WORDS = {
    "person": "person", "people": "person", "pedestrian": "person",
    "someone": "person", "man": "person", "woman": "person",
    "car": "car", "cars": "car", "vehicle": "car", "vehicles": "car",
    "truck": "truck", "trucks": "truck", "bus": "bus", "buses": "bus",
    "bike": "bicycle", "bicycle": "bicycle", "motorcycle": "motorcycle",
    "motorbike": "motorcycle", "dog": "dog", "cat": "cat",
}
_COLOR_WORDS = {
    "red": "red", "blue": "blue", "green": "green", "black": "black",
    "white": "white", "silver": "silver", "gray": "gray", "grey": "gray",
    "yellow": "yellow", "orange": "orange", "brown": "brown",
}
_SCENE_WORDS = {
    "highway": "highway", "intersection": "intersection",
    "parking": "parking", "street": "street",
    # "handheld" covers phone/vertical clips that the pipeline no longer
    # force-fits into a fixed-camera label like "intersection" (see
    # detect_scene_type()'s portrait-frame check).
    "handheld": "handheld", "phone": "handheld", "vertical": "handheld",
}
_TOD_WORDS = {
    "night": "night", "nighttime": "night", "day": "day", "daytime": "day",
    "dusk": "dusk_dawn", "dawn": "dusk_dawn",
}
# Day-part words that map to hour ranges rather than the time_of_day column.
_DAYPART_HOURS = {
    "morning": (5, 12), "afternoon": (12, 17), "evening": (17, 21),
}
_STOPWORDS = {
    "a", "an", "the", "on", "in", "at", "of", "and", "or", "with", "show",
    "me", "all", "any", "find", "search", "for", "clips", "clip", "video",
    "videos", "segment", "segments", "footage", "from", "to",
}

_NOT_A_CAMERA_ID = (set(_STOPWORDS) | set(_CLASS_WORDS) | set(_COLOR_WORDS) | set(_SCENE_WORDS)
                    | set(_TOD_WORDS) | set(_DAYPART_HOURS) | {"era", "ras", "today", "yesterday", "after", "before", "between"})

# The pipeline stores timestamps as 20260315T213000Z; older rows and tests use
# 2026-03-15T21:30:00Z. strftime() reads only the second form (it returns NULL
# for the first), so every time filter works on a normalized compact string.
_TS = "replace(replace(replace(timestamp, '-', ''), ':', ''), ' ', 'T')"
# Timestamps are UTC, but "after 9pm" and "today" mean the viewer's local
# clock. SQLite's 'localtime' modifier converts with the server's time zone
# (DST included), so hour and date filters compare local values.
_ISO_UTC = (f"substr({_TS}, 1, 4) || '-' || substr({_TS}, 5, 2) || '-' || "
            f"substr({_TS}, 7, 2) || ' ' || substr({_TS}, 10, 2) || ':' || "
            f"substr({_TS}, 12, 2) || ':' || substr({_TS}, 14, 2)")
_LOCAL = f"datetime({_ISO_UTC}, 'localtime')"
_HOUR_EXPR = f"CAST(strftime('%H', {_LOCAL}) AS INTEGER)"
_LOCAL_DAY = f"strftime('%Y%m%d', {_LOCAL})"


def _to_24h(hour: int, ampm: str | None) -> int:
    hour = hour % 12 if ampm else hour
    if ampm == "pm":
        hour += 12
    return min(max(hour, 0), 23)


def _parse_time_windows(text: str, clauses: list, params: list, explain: dict) -> str:
    """Hour windows ("between 9am and 5pm", "after 6pm", "before 8"). Returns the leftover text."""
    # Time windows first (their words must not fall through to free text).
    m = re.search(r"between\s+(\d{1,2})\s*(am|pm)?\s+and\s+(\d{1,2})\s*(am|pm)?", text)
    if m:
        h1 = _to_24h(int(m.group(1)), m.group(2))
        h2 = _to_24h(int(m.group(3)), m.group(4))
        if h1 <= h2:
            clauses.append(f"{_HOUR_EXPR} >= ? AND {_HOUR_EXPR} < ?")
        else:
            # "between 9pm and 5am" runs through midnight.
            clauses.append(f"({_HOUR_EXPR} >= ? OR {_HOUR_EXPR} < ?)")
        params.extend([h1, h2])
        explain["hours"] = [h1, h2]
        text = text.replace(m.group(0), " ")
    m = re.search(r"after\s+(\d{1,2})(?![\d-])(?::\d{2})?\s*(am|pm)?", text)
    if m:
        h = _to_24h(int(m.group(1)), m.group(2))
        clauses.append(f"{_HOUR_EXPR} >= ?")
        params.append(h)
        explain["after_hour"] = h
        text = text.replace(m.group(0), " ")
    m = re.search(r"before\s+(\d{1,2})(?![\d-])(?::\d{2})?\s*(am|pm)?", text)
    if m:
        h = _to_24h(int(m.group(1)), m.group(2))
        clauses.append(f"{_HOUR_EXPR} < ?")
        params.append(h)
        explain["before_hour"] = h
        text = text.replace(m.group(0), " ")
    return text


def _parse_dates(text: str, clauses: list, params: list, explain: dict) -> str:
    """An ISO date, "today" or "yesterday". Returns the leftover text."""
    # Absolute date (ISO) and relative days. timestamp is TEXT, ISO-ordered,
    # so a date is a simple prefix match on the bound value.
    m = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", text)
    if m:
        clauses.append(f"{_LOCAL_DAY} = ?")
        params.append(m.group(1).replace("-", ""))
        explain["date"] = m.group(1)
        text = text.replace(m.group(0), " ")
    m = re.search(r"\b(?:last|past)\s+(\d{1,3})\s+days?\b", text) or re.search(r"\b(this week)\b", text)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else 7
        since = (date.today() - timedelta(days=max(n - 1, 0))).isoformat()
        clauses.append(f"{_LOCAL_DAY} >= ?")
        params.append(since.replace("-", ""))
        explain["since"] = since
        text = text.replace(m.group(0), " ")
    for word, delta in (("today", 0), ("yesterday", 1)):
        if re.search(rf"\b{word}\b", text):
            day = (date.today() - timedelta(days=delta)).isoformat()
            clauses.append(f"{_LOCAL_DAY} = ?")
            params.append(day.replace("-", ""))
            explain["date"] = day
            text = re.sub(rf"\b{word}\b", " ", text)
    return text


def _parse_camera(text: str, clauses: list, params: list, explain: dict) -> str:
    """"cam2", "camera 2", "camera_north". Returns the leftover text."""
    # Camera: "cam2", "camera 2", "camera_north".
    m = re.search(r"\bcam(?:era)?[\s_]*([a-z0-9_-]+)\b", text)
    if m and m.group(1) in _NOT_A_CAMERA_ID:
        m = None  # "camera footage" asks about footage, it does not name a camera
    if m:
        cam = m.group(1)
        clauses.append("camera_id LIKE '%' || ? || '%'")
        params.append(cam)
        explain["camera"] = cam
        text = text.replace(m.group(0), " ")
    return text


def _parse_counts(text: str, clauses: list, params: list, explain: dict) -> str:
    """"more than 2 people", "at least 3 cars". Returns the leftover text."""
    # Count comparisons: "more than 2 people", "at least 3 cars".
    m = re.search(r"(?:more than|over|at least)\s+(\d+)\s+(people|persons|person|cars|vehicles)", text)
    if m:
        n = int(m.group(1))
        col = "person_count" if m.group(2).startswith("p") else "vehicle_count"
        op = ">=" if "at least" in m.group(0) else ">"
        clauses.append(f"{col} {op} ?")
        params.append(n)
        explain["count"] = {col: f"{op} {n}"}
        text = text.replace(m.group(0), " ")
    return text


# How something moves is not stored per clip. These words must not become free
# text, which would have to appear in the clip's data and so match nothing.
_MOTION_WORDS = {"parked": "still", "stationary": "still", "stopped": "still",
                 "motionless": "still", "moving": "moving", "driving": "moving"}
_FILLER = {"that", "is", "are", "was", "were", "not", "still"}


def _without_motion_words(tokens: list[str], explain: dict) -> list[str]:
    """The words left to filter on, noting how the thing was said to move."""
    motion = [_MOTION_WORDS[t] for t in tokens if t in _MOTION_WORDS]
    if not motion:
        return tokens
    explain["motion"] = motion[0]
    left = [t for t in tokens if t not in _MOTION_WORDS and t not in _FILLER]
    # "parked" on its own means parked vehicles.
    if "parked" in tokens and not any(t in _CLASS_WORDS for t in left):
        left.append("car")
    return left


def _parse_word_filters(text: str, clauses: list, params: list, explain: dict) -> list[str]:
    """Map colors, classes, scenes and times of day; returns the unknown words."""
    # Word-mapped filters over the remaining tokens.
    free_text: list[str] = []
    for token in _without_motion_words(re.findall(r"[a-z0-9_-]+", text), explain):
        if token in _STOPWORDS:
            continue
        if token in _COLOR_WORDS:
            clauses.append("dominant_color = ?")
            params.append(_COLOR_WORDS[token])
            explain.setdefault("colors", []).append(_COLOR_WORDS[token])
        elif token in _CLASS_WORDS:
            # object_classes is a JSON array in TEXT (e.g. ["car","person"]);
            # a quoted LIKE match is exact per class name.
            clauses.append("(object_classes LIKE '%' || ? || '%' OR object_type = ?)")
            cls = _CLASS_WORDS[token]
            params.extend([f'"{cls}"', "vehicle" if cls in ("car", "truck", "bus") else cls])
            explain.setdefault("classes", []).append(cls)
        elif token in _SCENE_WORDS:
            clauses.append("scene_type = ?")
            params.append(_SCENE_WORDS[token])
            explain.setdefault("scenes", []).append(_SCENE_WORDS[token])
        elif token in _TOD_WORDS:
            clauses.append("time_of_day = ?")
            params.append(_TOD_WORDS[token])
            explain.setdefault("time_of_day", []).append(_TOD_WORDS[token])
        elif token in _DAYPART_HOURS:
            lo, hi = _DAYPART_HOURS[token]
            clauses.append(f"{_HOUR_EXPR} >= ? AND {_HOUR_EXPR} < ?")
            params.extend([lo, hi])
            explain["hours"] = [lo, hi]
        else:
            free_text.append(token)
    return free_text


# Every unknown word adds an ANDed clause, and SQLite refuses an expression
# tree past a fixed depth, so long phrases are cut instead of failing.
MAX_PHRASE_CHARS = 200
MAX_FREE_TEXT_TOKENS = 20


def parse(q: str) -> dict[str, Any]:
    """Parse a phrase into SQL filter clauses + bound params.

    Returns {"clauses": [sql...], "params": [...], "explain": {...}}.
    ``explain`` echoes what was understood so the UI can show it and the
    user can correct a misread instead of silently getting wrong results.
    """
    text = (q or "").strip().lower()[:MAX_PHRASE_CHARS]
    clauses: list[str] = []
    params: list[Any] = []
    explain: dict[str, Any] = {}

    # Stage order matters: each stage removes the words it understood, so
    # later stages (and the free text fallback) never see them.
    text = _parse_time_windows(text, clauses, params, explain)
    text = _parse_dates(text, clauses, params, explain)
    text = _parse_camera(text, clauses, params, explain)
    text = _parse_counts(text, clauses, params, explain)
    free_text = _parse_word_filters(text, clauses, params, explain)[:MAX_FREE_TEXT_TOKENS]

    # Unknown words degrade to a broad LIKE, never an error (R5 acceptance).
    for token in free_text:
        clauses.append(
            "(object_classes LIKE '%' || ? || '%' OR camera_id LIKE '%' || ? || '%'"
            " OR scene_type LIKE '%' || ? || '%' OR file_path LIKE '%' || ? || '%')"
        )
        params.extend([token, token, token, token])
    if free_text:
        explain["free_text"] = free_text

    return {"clauses": clauses, "params": params, "explain": explain}


def split_filters(q: str) -> dict[str, Any]:
    """The exact filters in a phrase (times, dates, camera, counts) and the rest.

    Visual search applies the filters in SQL and lets CLIP judge the words
    that describe what things look like ("red truck at night"), which stay in
    ``rest``.
    """
    text = (q or "").strip().lower()[:MAX_PHRASE_CHARS]
    clauses: list[str] = []
    params: list[Any] = []
    explain: dict[str, Any] = {}
    for stage in (_parse_time_windows, _parse_dates, _parse_camera, _parse_counts):
        text = stage(text, clauses, params, explain)
    words = text.split()
    # "person on cam2" leaves a dangling "on" once the camera is taken out.
    while words and words[-1] in _STOPWORDS:
        words.pop()
    return {"clauses": clauses, "params": params, "explain": explain, "rest": " ".join(words)}


def _with_seek(row: dict, wanted: list) -> dict:
    """Add ``seek_seconds``: where in the clip the searched thing first appears.

    ``detection_times`` is a JSON object {class: seconds}. When the phrase named
    classes, the earliest of those wins; with no class in the phrase, the
    earliest of anything detected. None when the clip has no timings (clips
    made before they were stored).
    """
    raw = row.pop("detection_times", None)
    seek = None
    try:
        times = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        times = {}
    if isinstance(times, dict) and times:
        # "car" in a phrase also covers truck and bus, as the class filter does.
        group = {"car": {"car", "truck", "bus", "motorcycle"}}
        names = set()
        for w in wanted:
            names |= group.get(w, {w})
        vals = [float(v) for k, v in times.items()
                if (not names or k in names) and isinstance(v, (int, float))]
        if vals:
            seek = min(vals)
    row["seek_seconds"] = seek
    return row


def search(q: str, db_path: str, limit: int = 100) -> dict[str, Any]:
    """Run a parsed phrase against the segments DB. Parameterized throughout.

    Runs the idempotent schema migration first: an archive DB written by an
    older SVCS lacks the v2 metadata columns (object_classes, dominant_color,
    scene_type, ...) because the ALTER TABLE migrations only ran at pipeline
    startup, so the first smart search against a real deployment's DB died
    with "no such column: object_classes". initialize_database() is designed
    to be re-run against old databases and adds only what is missing.
    """
    from surveillance.storage.db.schema import initialize_database
    initialize_database(db_path)

    parsed = parse(q)
    where = " AND ".join(["(hidden IS NULL OR hidden = 0)"] + parsed["clauses"])
    sql = (
        "SELECT id, timestamp, camera_id, file_path, object_type, object_classes,"
        " dominant_color, scene_type, time_of_day, person_count, vehicle_count,"
        " duration, file_size, detection_times, mode FROM segments"
        f" WHERE {where} ORDER BY timestamp DESC LIMIT ?"
    )
    limit = max(1, min(int(limit), 500))
    conn = sqlite3.connect(db_path)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(sql, [*parsed["params"], limit]).fetchall()
    finally:
        conn.close()
    return {
        "query": q,
        "explain": parsed["explain"],
        "count": len(rows),
        "segments": [_with_seek(dict(r), parsed["explain"].get("classes") or []) for r in rows],
    }
