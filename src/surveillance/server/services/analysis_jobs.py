"""
Runs one video analysis at a time in the background and keeps the reports.

Reports are cached in the app's cache folder, keyed by the files' paths, sizes
and modification times, so opening a clip again is instant.
Author: Bloodawn (KheivenD), 2026-12-30 (advanced metrics).
"""

import hashlib
import json
import logging
import sqlite3
import threading
from pathlib import Path

from surveillance.engine.analysis import report
from surveillance.server.services.sqlite_uri import readonly_uri
from surveillance.storage import compressed_index as cidx
from surveillance.storage.paths import cache_dir

log = logging.getLogger(__name__)

_lock = threading.Lock()
# The one job: {"id", "state": running|done|error, "stage", "progress", "error"}
_job: dict = {}


def _cache_dir() -> Path:
    folder = cache_dir() / "analysis"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _job_id(path: Path, source: "Path | None") -> str:
    key = f"{report.SCHEMA}|{cidx.signature(path)}|{cidx.signature(source) if source else ''}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def load(job_id: str) -> "dict | None":
    """A cached report. ``job_id`` is checked so it can only name a cache file."""
    if len(job_id) != 24 or any(c not in "0123456789abcdef" for c in job_id):
        return None
    try:
        return json.loads((_cache_dir() / f"{job_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def find_source(path: Path) -> "Path | None":
    """The file ``path`` was compressed from, when SVCS made it and it still exists."""
    entries, _ = cidx._entries_for_read()
    target = str(path.resolve())
    for entry in entries.values():
        if target in cidx.entry_outputs(entry):
            source = Path(entry.get("source", ""))
            if source.is_file() and cidx.signature(source) == entry.get("signature"):
                return source
    return None


def clip_record(path: Path) -> "dict | None":
    """What SVCS noted when it wrote this clip: mode, codec, detections."""
    for folder in list(path.parents)[:3]:
        db = folder / "metadata.db"
        if not db.is_file():
            continue
        try:
            conn = sqlite3.connect(readonly_uri(db), uri=True)
            conn.row_factory = sqlite3.Row
            try:
                rows = conn.execute("SELECT * FROM segments WHERE file_path LIKE ?",
                                    (f"%{path.name}",)).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            continue
        for row in reversed(rows):
            if Path(row["file_path"]).name != path.name:
                continue
            data = dict(row)
            keep = ("timestamp", "camera_id", "mode", "codec", "codec_requested", "crf",
                    "roi_count", "person_count", "vehicle_count")
            out = {k: data.get(k) for k in keep}
            try:
                out["detection_times"] = json.loads(data.get("detection_times") or "{}")
            except ValueError:
                out["detection_times"] = {}
            return out
    return None


def _run(job_id: str, path: Path, source: "Path | None") -> None:
    def _progress(stage, frac):
        with _lock:
            _job.update(stage=stage, progress=round(frac, 3))

    try:
        result = report.analyze(path, source, _progress)
        result["id"] = job_id
        result["record"] = clip_record(path)
        tmp = _cache_dir() / f"{job_id}.tmp"
        tmp.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
        tmp.replace(_cache_dir() / f"{job_id}.json")
        with _lock:
            _job.update(state="done", progress=1.0)
    except ValueError as exc:
        with _lock:
            _job.update(state="error", error=str(exc))
    except Exception:  # noqa: BLE001 - a background job must always end in a state
        log.exception("Video analysis failed for %s", path.name)
        with _lock:
            _job.update(state="error", error="The analysis failed. The log has the details.")


def start(path: Path, source: "Path | None") -> "tuple[dict, bool]":
    """(job, accepted). Refused while another file is being analyzed."""
    job_id = _job_id(path, source)
    if load(job_id):
        return {"id": job_id, "state": "done"}, True
    with _lock:
        if _job.get("state") == "running":
            return dict(_job), _job["id"] == job_id
        _job.clear()
        _job.update(id=job_id, state="running", stage="Starting", progress=0.0,
                    file_name=path.name)
        snapshot = dict(_job)
    threading.Thread(target=_run, args=(job_id, path, source), daemon=True,
                     name="video-analysis").start()
    return snapshot, True


def status(job_id: str) -> "dict | None":
    with _lock:
        if _job.get("id") == job_id:
            return dict(_job)
    return {"id": job_id, "state": "done"} if load(job_id) else None
