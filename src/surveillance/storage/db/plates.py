"""
Tables for known vehicles, kept in the same metadata.db as the segments.

``known_plates`` is the list the user writes. ``plate_sightings`` holds one row
per plate read in a clip, and ``plate_scanned`` records which clips are done.
Whether a sighting is "known" is worked out when it is listed, so adding or
removing a plate applies to old footage too.
"""
from __future__ import annotations

import re
from pathlib import Path

from surveillance.storage.db.schema import get_connection

_VISIBLE = "(s.hidden IS NULL OR s.hidden = 0) AND s.file_path NOT LIKE '%.enc'"
# Clips the detector saw a vehicle in, plus older rows that never recorded it.
_MAY_HOLD_A_VEHICLE = "(s.vehicle_count > 0 OR s.object_classes IS NULL)"
_LOOK_ALIKE = str.maketrans("OI", "01")
_NOT_PLATE = re.compile(r"[^A-Z0-9]")


def plate_key(text: str) -> str:
    """What two reads of one plate have in common: OCR mixes up O/0 and I/1."""
    return _NOT_PLATE.sub("", str(text).upper()).translate(_LOOK_ALIKE)


def ensure_tables(db_path: str | Path) -> None:
    with get_connection(db_path) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS known_plates ("
                     " key TEXT PRIMARY KEY, plate TEXT NOT NULL, name TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS plate_sightings ("
                     " id INTEGER PRIMARY KEY AUTOINCREMENT, segment_id INTEGER NOT NULL,"
                     " key TEXT NOT NULL, plate TEXT NOT NULL, seconds REAL NOT NULL,"
                     " confidence REAL NOT NULL)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_plate_key ON plate_sightings(key)")
        conn.execute("CREATE TABLE IF NOT EXISTS plate_scanned (segment_id INTEGER PRIMARY KEY)")


def add_known(db_path: str | Path, plate: str, name: str) -> None:
    """Add or rename a vehicle. ValueError when the text cannot be a plate."""
    shown = _NOT_PLATE.sub("", str(plate).upper())
    if not 4 <= len(shown) <= 9:
        raise ValueError("A plate is 4 to 9 letters and digits")
    with get_connection(db_path) as conn:
        conn.execute("INSERT OR REPLACE INTO known_plates (key, plate, name) VALUES (?, ?, ?)",
                     (plate_key(shown), shown, str(name).strip()[:80]))


def remove_known(db_path: str | Path, plate: str) -> None:
    with get_connection(db_path) as conn:
        conn.execute("DELETE FROM known_plates WHERE key = ?", (plate_key(plate),))


def known(db_path: str | Path) -> list[dict]:
    with get_connection(db_path) as conn:
        rows = conn.execute("SELECT plate, name FROM known_plates ORDER BY name, plate").fetchall()
    return [{"plate": plate, "name": name} for plate, name in rows]


def prune(db_path: str | Path) -> None:
    """Drop what was read from clips that were removed, hidden or encrypted."""
    keep = f"SELECT s.id FROM segments s WHERE {_VISIBLE}"
    with get_connection(db_path) as conn:
        conn.execute(f"DELETE FROM plate_sightings WHERE segment_id NOT IN ({keep})")
        conn.execute(f"DELETE FROM plate_scanned WHERE segment_id NOT IN ({keep})")


def pending(db_path: str | Path) -> list[tuple[int, str, float]]:
    """(segment_id, file_path, duration) of clips still to be read, oldest first."""
    with get_connection(db_path) as conn:
        return conn.execute(
            f"SELECT s.id, s.file_path, s.duration FROM segments s WHERE {_VISIBLE}"
            f" AND {_MAY_HOLD_A_VEHICLE} AND s.id NOT IN (SELECT segment_id FROM plate_scanned)"
            " ORDER BY s.timestamp").fetchall()


def save(db_path: str | Path, segment_id: int, rows: list) -> None:
    """Record one clip as read. ``rows`` is [(plate, seconds, confidence)]."""
    with get_connection(db_path) as conn:
        conn.execute("DELETE FROM plate_sightings WHERE segment_id = ?", (segment_id,))
        conn.executemany(
            "INSERT INTO plate_sightings (segment_id, key, plate, seconds, confidence)"
            " VALUES (?, ?, ?, ?, ?)",
            [(segment_id, plate_key(plate), plate, seconds, confidence)
             for plate, seconds, confidence in rows])
        conn.execute("INSERT OR REPLACE INTO plate_scanned (segment_id) VALUES (?)", (segment_id,))


def sightings(db_path: str | Path, limit: int = 100) -> list[dict]:
    """The newest ``limit`` sightings, oldest of them first.

    status is "unknown" (not on the list), "new camera" (listed, seen before,
    but never on this camera) or "known".
    """
    earlier = ("SELECT 1 FROM plate_sightings p JOIN segments t ON t.id = p.segment_id"
               " WHERE p.key = v.key AND t.timestamp < s.timestamp")
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT v.plate, k.name, s.camera_id, s.timestamp, s.file_path, v.seconds,"
            " v.confidence,"
            " CASE WHEN k.key IS NULL THEN 'unknown'"
            f" WHEN EXISTS ({earlier}) AND NOT EXISTS ({earlier} AND t.camera_id = s.camera_id)"
            " THEN 'new camera' ELSE 'known' END"
            " FROM plate_sightings v JOIN segments s ON s.id = v.segment_id"
            " LEFT JOIN known_plates k ON k.key = v.key"
            f" WHERE {_VISIBLE} ORDER BY s.timestamp DESC, v.id DESC LIMIT ?", (limit,)).fetchall()
    names = ("plate", "name", "camera_id", "timestamp", "file_path", "seconds",
             "confidence", "status")
    return [dict(zip(names, row)) for row in reversed(rows)]
