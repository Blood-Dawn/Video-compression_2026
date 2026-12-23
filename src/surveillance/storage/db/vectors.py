"""
Tables for visual search, kept in the same metadata.db as the segments.

``visual_vectors`` holds one CLIP vector per picture taken from a clip;
``visual_indexed`` records which clips are done, with which model.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from surveillance.storage.db.schema import get_connection

_VISIBLE = "(s.hidden IS NULL OR s.hidden = 0) AND s.file_path NOT LIKE '%.enc'"


def ensure_tables(db_path: str | Path) -> None:
    with get_connection(db_path) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS visual_vectors ("
                     " id INTEGER PRIMARY KEY AUTOINCREMENT, segment_id INTEGER NOT NULL,"
                     " seconds REAL NOT NULL, box TEXT, vec BLOB NOT NULL)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_visual_segment ON visual_vectors(segment_id)")
        conn.execute("CREATE TABLE IF NOT EXISTS visual_indexed ("
                     " segment_id INTEGER PRIMARY KEY, model TEXT NOT NULL, note TEXT)")


def prune(db_path: str | Path) -> None:
    """Drop vectors of clips that were removed, hidden or encrypted."""
    keep = f"SELECT s.id FROM segments s WHERE {_VISIBLE}"
    with get_connection(db_path) as conn:
        conn.execute(f"DELETE FROM visual_vectors WHERE segment_id NOT IN ({keep})")
        conn.execute(f"DELETE FROM visual_indexed WHERE segment_id NOT IN ({keep})")


def pending(db_path: str | Path, model: str) -> list[tuple[int, str, float]]:
    """(segment_id, file_path, duration) of visible clips not yet indexed."""
    with get_connection(db_path) as conn:
        return conn.execute(
            f"SELECT s.id, s.file_path, s.duration FROM segments s WHERE {_VISIBLE}"
            " AND s.id NOT IN (SELECT segment_id FROM visual_indexed WHERE model = ?)"
            " ORDER BY s.timestamp DESC", (model,)).fetchall()


def counts(db_path: str | Path, model: str) -> tuple[int, int]:
    """(clips indexed, visible clips)."""
    with get_connection(db_path) as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM segments s WHERE {_VISIBLE}").fetchone()[0]
    return total - len(pending(db_path, model)), total


def save(db_path: str | Path, segment_id: int, model: str, rows: list, note: str = "") -> None:
    """Replace one clip's vectors. ``rows`` is [(seconds, box, float16 bytes)]."""
    with get_connection(db_path) as conn:
        conn.execute("DELETE FROM visual_vectors WHERE segment_id = ?", (segment_id,))
        conn.executemany(
            "INSERT INTO visual_vectors (segment_id, seconds, box, vec) VALUES (?, ?, ?, ?)",
            [(segment_id, seconds, json.dumps(box) if box else None, vec)
             for seconds, box, vec in rows])
        conn.execute("INSERT OR REPLACE INTO visual_indexed (segment_id, model, note)"
                     " VALUES (?, ?, ?)", (segment_id, model, note or None))


def matching(db_path: str | Path, model: str, clauses: list[str], params: list,
             chunk: int = 20000) -> Iterator[list[tuple]]:
    """Vectors of visible clips that pass the metadata filters, in chunks.

    ``clauses`` come from nl_query and name columns of ``segments``; every
    value is bound. Rows are (vector_id, segment_id, seconds, vec).
    """
    where = " AND ".join([_VISIBLE, "i.model = ?", *clauses])
    with get_connection(db_path) as conn:
        cursor = conn.execute(
            "SELECT v.id, v.segment_id, v.seconds, v.vec FROM visual_vectors v"
            " JOIN segments s ON s.id = v.segment_id"
            f" JOIN visual_indexed i ON i.segment_id = v.segment_id WHERE {where}",
            [model, *params])
        while batch := cursor.fetchmany(chunk):
            yield batch


def segment_rows(db_path: str | Path, ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT id, timestamp, camera_id, file_path, duration FROM segments"
            f" WHERE id IN ({marks})", ids).fetchall()
    names = ("id", "timestamp", "camera_id", "file_path", "duration")
    return {row[0]: dict(zip(names, row)) for row in rows}


def moment(db_path: str | Path, vector_id: int) -> tuple[str, float, list | None] | None:
    """(file_path, seconds, box) behind one stored vector."""
    with get_connection(db_path) as conn:
        found = conn.execute(
            "SELECT s.file_path, v.seconds, v.box FROM visual_vectors v"
            f" JOIN segments s ON s.id = v.segment_id WHERE v.id = ? AND {_VISIBLE}",
            (vector_id,)).fetchone()
    if not found:
        return None
    return found[0], found[1], json.loads(found[2]) if found[2] else None
