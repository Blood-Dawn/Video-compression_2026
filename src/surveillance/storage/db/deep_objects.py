"""
Tables for Deep search, kept in the same metadata.db as the segments.

``deep_videos`` holds one row per scanned file; ``deep_objects`` one row per
car, person or pet seen in it, with a small picture and its search vectors.
Both go away when the file they came from is deleted or encrypted.
"""
from __future__ import annotations

import json
from pathlib import Path

from surveillance.storage.db.schema import get_connection

_OBJECT_COLUMNS = ("id", "video_id", "name", "first_s", "last_s", "moved", "box", "colors",
                   "plate", "from_still")


def ensure_tables(db_path: str | Path) -> None:
    with get_connection(db_path) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS deep_videos ("
                     " id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL UNIQUE,"
                     " duration REAL NOT NULL, scanned_at TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS deep_objects ("
                     " id INTEGER PRIMARY KEY AUTOINCREMENT, video_id INTEGER NOT NULL,"
                     " name TEXT NOT NULL, first_s REAL NOT NULL, last_s REAL NOT NULL,"
                     " moved INTEGER NOT NULL, box TEXT NOT NULL, colors TEXT NOT NULL,"
                     " plate TEXT, vec BLOB NOT NULL, thumb BLOB NOT NULL)")
        if "from_still" not in [row[1] for row in conn.execute("PRAGMA table_info(deep_objects)")]:
            conn.execute("ALTER TABLE deep_objects ADD COLUMN from_still INTEGER NOT NULL DEFAULT 0")
        if "track" not in [row[1] for row in conn.execute("PRAGMA table_info(deep_objects)")]:
            conn.execute("ALTER TABLE deep_objects ADD COLUMN track TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_deep_video ON deep_objects(video_id)")


def save(db_path: str | Path, path: str, duration: float, scanned_at: str,
         objects: list[dict]) -> int:
    """Replace whatever was stored for ``path``. Returns the video's id."""
    with get_connection(db_path) as conn:
        _remove(conn, "path = ?", path)
        video_id = conn.execute(
            "INSERT INTO deep_videos (path, duration, scanned_at) VALUES (?, ?, ?)",
            (path, duration, scanned_at)).lastrowid
        conn.executemany(
            "INSERT INTO deep_objects (video_id, name, first_s, last_s, moved, box, colors,"
            " plate, vec, thumb, from_still, track) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(video_id, o["name"], o["first_s"], o["last_s"], int(o["moved"]),
              json.dumps(o["box"]), json.dumps(o["colors"]), o["plate"], o["vec"], o["thumb"],
              int(o.get("from_still", False)), json.dumps(o.get("path", []), separators=(",", ":")))
             for o in objects])
    return video_id


def _remove(conn, where: str, value) -> None:
    conn.execute("DELETE FROM deep_objects WHERE video_id IN"
                 f" (SELECT id FROM deep_videos WHERE {where})", (value,))
    conn.execute(f"DELETE FROM deep_videos WHERE {where}", (value,))


def forget(db_path: str | Path, video_id: int) -> None:
    with get_connection(db_path) as conn:
        _remove(conn, "id = ?", video_id)


def repoint(db_path: str | Path, old: str, new: str) -> None:
    """A scanned file was replaced by a copy with the same timeline."""
    ensure_tables(db_path)
    with get_connection(db_path) as conn:
        _remove(conn, "path = ?", new)
        conn.execute("UPDATE deep_videos SET path = ? WHERE path = ?", (new, old))


def videos(db_path: str | Path) -> list[dict]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT v.id, v.path, v.duration, v.scanned_at, COUNT(o.id) FROM deep_videos v"
            " LEFT JOIN deep_objects o ON o.video_id = v.id"
            " GROUP BY v.id ORDER BY v.scanned_at DESC, v.id DESC").fetchall()
    return [dict(zip(("id", "path", "duration", "scanned_at", "objects"), row)) for row in rows]


def objects(db_path: str | Path, video_id: int | None = None,
            object_id: int | None = None) -> list[dict]:
    """Stored appearances (without their pictures and vectors), in the order seen."""
    where, params = ("WHERE video_id = ?", (video_id,)) if video_id else ("", ())
    if object_id:
        where, params = "WHERE id = ?", (object_id,)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"SELECT {', '.join(_OBJECT_COLUMNS)} FROM deep_objects {where}"
            " ORDER BY video_id DESC, first_s", params).fetchall()
    out = [dict(zip(_OBJECT_COLUMNS, row)) for row in rows]
    # One decode for each column is several times faster than one for each row.
    for column in ("box", "colors"):
        for item, value in zip(out, json.loads(f"[{','.join(item[column] for item in out)}]")):
            item[column] = value
    return out


def keys(db_path: str | Path) -> list[tuple[int, str]]:
    """(object id, when its video was scanned) for every appearance, by id."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT o.id, v.scanned_at FROM deep_objects o JOIN deep_videos v"
            " ON v.id = o.video_id ORDER BY o.id").fetchall()
    return [tuple(row) for row in rows]


def vectors(db_path: str | Path, ids: list[int]) -> dict[int, bytes]:
    """{object id: stored search vectors} for the asked objects."""
    found = {}
    with get_connection(db_path) as conn:
        for start in range(0, len(ids), 500):
            part = ids[start:start + 500]
            marks = ",".join("?" * len(part))
            found.update((row[0], row[1]) for row in conn.execute(
                f"SELECT id, vec FROM deep_objects WHERE id IN ({marks})", part))
    return found


def box_paths(db_path: str | Path, path: str) -> list[tuple[str, list]]:
    """(name, [[seconds, x, y, w, h], ...]) for each appearance in one video.
    Scans made before boxes were kept have none."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT o.name, o.track FROM deep_objects o JOIN deep_videos v ON v.id = o.video_id"
            " WHERE v.path = ? AND o.track IS NOT NULL ORDER BY o.first_s, o.id", (path,)).fetchall()
    return [(name, json.loads(track)) for name, track in rows if track != "[]"]


def thumb(db_path: str | Path, object_id: int) -> tuple[str, bytes] | None:
    """(video path, JPEG) for one appearance."""
    with get_connection(db_path) as conn:
        found = conn.execute(
            "SELECT v.path, o.thumb FROM deep_objects o JOIN deep_videos v ON v.id = o.video_id"
            " WHERE o.id = ?", (object_id,)).fetchone()
    return (found[0], found[1]) if found else None
