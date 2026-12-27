"""
What was detected in each compressed clip, for the Library grid.

The pipeline records every segment it writes in a metadata.db next to the
output (object_classes is a JSON list such as ["person","car"]). The Library
lists files by walking folders, so this module joins the two: for a video it
looks for a metadata.db in the same folder or up to two folders above, and
matches the segment by file name.

Each db is read once and cached until its modified time changes, so a page of
200 clips costs a handful of small queries, not 200.

Author: Bloodawn (KheivenD), 2026-11-25.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path

from surveillance.server.logging_setup import log
from surveillance.server.services.sqlite_uri import readonly_uri

_MODE_RE = re.compile(r"(?:^|[\\/_ .-])(mode[0-3])(?:$|[\\/_ .-])", re.IGNORECASE)

# The mode the encoder put just before the timestamp. Checked first, because a
# source file may itself have "mode1" in its name.
_NAME_MODE_RE = re.compile(
    r"_(mode[0-3])_\d{8}T\d{6}Z(?:_\d+)?\.mp4(?:\.enc)?$", re.IGNORECASE)

_lock = threading.Lock()
# db path -> (mtime, {file name lower: (classes tuple, person_count, vehicle_count)})
_cache: dict[str, tuple[float, dict]] = {}

# Names the pipeline writes that mean the same thing to a person.
_FRIENDLY = {"car": "vehicle", "truck": "vehicle", "bus": "vehicle",
             "motorcycle": "vehicle", "motorbike": "vehicle", "bicycle": "bicycle"}


def mode_of(path: str) -> str | None:
    """mode0..mode3 when the path or file name says which mode made the clip."""
    m = _NAME_MODE_RE.search(str(path)) or _MODE_RE.search(str(path))
    return m.group(1).lower() if m else None


def _norm_name(name: str) -> str:
    n = Path(str(name).replace("\\", "/")).name.lower()
    return n[:-4] if n.endswith(".enc") else n


def _cache_stamp(db: Path) -> tuple:
    """mtime and size of metadata.db and its WAL file.

    The pipeline writes in WAL mode, so new rows land in ``metadata.db-wal``
    and the main file does not change until a checkpoint.
    """
    stamp = [db.stat()]
    try:
        stamp.append(Path(str(db) + "-wal").stat())
    except OSError:
        pass
    return tuple((st.st_mtime, st.st_size) for st in stamp)


def _load_db(db: Path) -> dict:
    try:
        mtime = _cache_stamp(db)
    except OSError:
        return {}
    key = str(db)
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] == mtime:
            return hit[1]
    index: dict = {}
    try:
        conn = sqlite3.connect(readonly_uri(db), uri=True, timeout=2)
        try:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(segments)")}
            if "object_classes" in cols:
                person = "COALESCE(person_count,0)" if "person_count" in cols else "0"
                vehicle = "COALESCE(vehicle_count,0)" if "vehicle_count" in cols else "0"
                rows = conn.execute(
                    f"SELECT file_path, COALESCE(object_classes,'[]'), {person}, {vehicle} FROM segments")
                for fp, raw, pc, vc in rows:
                    try:
                        classes = [str(c) for c in json.loads(raw or "[]")]
                    except (ValueError, TypeError):
                        classes = []
                    index[_norm_name(fp)] = (tuple(classes), int(pc or 0), int(vc or 0))
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log.debug("Could not read labels from %s: %s", db, exc)
        index = {}
    with _lock:
        _cache[key] = (mtime, index)
    return index


def _db_for(folder: Path) -> list[Path]:
    out = []
    for d in (folder, folder.parent, folder.parent.parent):
        db = d / "metadata.db"
        if db.is_file():
            out.append(db)
    return out


def recorded_by_pipeline(path: str) -> bool:
    """True when a metadata.db beside (or above) this file lists it as a segment."""
    p = Path(path)
    name = _norm_name(p.name)
    return any(name in _load_db(db) for db in _db_for(p.parent))


def tags_for(classes, person_count: int = 0, vehicle_count: int = 0) -> list[str]:
    """Short, human tags: person, vehicle, plus any other class by name."""
    tags: list[str] = []

    def add(t):
        if t and t not in tags:
            tags.append(t)

    if person_count > 0:
        add("person")
    if vehicle_count > 0:
        add("vehicle")
    for c in classes:
        c = c.strip().lower()
        add(_FRIENDLY.get(c, c))
    return tags


def attach(items: list[dict]) -> list[dict]:
    """Return copies of ``items`` with ``labels`` (list of tags) and ``mode``."""
    per_dir: dict[str, dict] = {}
    out = []
    for it in items:
        c = dict(it)
        c["mode"] = mode_of(it.get("path", ""))
        c["labels"] = []
        out.append(c)
    for c in out:
        p = Path(c.get("path", ""))
        key = str(p.parent)
        if key not in per_dir:
            merged: dict = {}
            for db in reversed(_db_for(p.parent)):     # nearest db wins
                merged.update(_load_db(db))
            per_dir[key] = merged
        hit = per_dir[key].get(_norm_name(p.name))
        if hit:
            classes, pc, vc = hit
            c["labels"] = tags_for(classes, pc, vc)
    return out
