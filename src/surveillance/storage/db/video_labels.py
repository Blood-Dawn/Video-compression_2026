"""
The labels a person made for each video, in metadata.db.

Kept apart from the Deep search tables: scanning again, or locking a video,
must never throw away hand work. Only boxes and names are stored, no pictures.
"""
from __future__ import annotations

import json
from pathlib import Path

from surveillance.storage.db.schema import get_connection


def ensure_table(db_path: str | Path) -> None:
    with get_connection(db_path) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS video_labels ("
                     " path TEXT PRIMARY KEY, tracks TEXT NOT NULL, saved_at TEXT NOT NULL)")


def load(db_path: str | Path, path: str) -> tuple[list, str] | None:
    """(tracks, when they were saved), or None when nobody labelled this video."""
    ensure_table(db_path)
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT tracks, saved_at FROM video_labels WHERE path = ?",
                           (path,)).fetchone()
    return (json.loads(row[0]), row[1]) if row else None


def save(db_path: str | Path, path: str, tracks: list, saved_at: str) -> None:
    ensure_table(db_path)
    with get_connection(db_path) as conn:
        conn.execute("INSERT OR REPLACE INTO video_labels (path, tracks, saved_at) VALUES (?, ?, ?)",
                     (path, json.dumps(tracks, separators=(",", ":")), saved_at))


def repoint(db_path: str | Path, old: str, new: str) -> None:
    """A labelled file was replaced by a copy with the same timeline."""
    ensure_table(db_path)
    with get_connection(db_path) as conn:
        conn.execute("UPDATE OR REPLACE video_labels SET path = ? WHERE path = ?", (new, old))
