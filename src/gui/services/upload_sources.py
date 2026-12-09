"""
src/gui/services/upload_sources.py

Which paired phone sent each uploaded video, so the Library can label it
"From <phone name>".

The chunked upload route records the sending device here when a phone (a
Bearer device token) finishes an upload. The Library joins the record back
onto its items by path. A compressed clip made from a phone upload inherits
the label through its recorded source.

Small JSON file in the data dir, written atomically, capped so it can never
grow without bound. Every function is best effort: a broken file means no
labels, never a failed upload or an empty Library.

Author: Bloodawn (KheivenD), 2026-12-09.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

try:
    from utils.paths import state_file
except ModuleNotFoundError:  # pragma: no cover - import path shim
    from src.utils.paths import state_file

_FILE_NAME = "upload_sources.json"
_MAX_ENTRIES = 2000
_lock = threading.Lock()


def _store_path() -> Path:
    return state_file(_FILE_NAME)


def _key(path: str) -> str:
    try:
        p = str(Path(path).resolve())
    except (OSError, ValueError):
        p = str(path)
    return os.path.normcase(p)


def _load() -> dict:
    try:
        data = json.loads(_store_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def record(path: str, device: str) -> None:
    """Remember that ``device`` sent the file now at ``path``."""
    device = "".join(ch for ch in str(device or "") if ch.isprintable()).strip()[:64]
    if not path or not device:
        return
    try:
        with _lock:
            data = _load()
            data[_key(path)] = {"device": device, "at": time.time()}
            if len(data) > _MAX_ENTRIES:
                newest = sorted(data.items(), key=lambda kv: kv[1].get("at", 0),
                                reverse=True)[:_MAX_ENTRIES]
                data = dict(newest)
            target = _store_path()
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, target)
    except OSError:
        pass


def device_for(path: str) -> str | None:
    rec = _load().get(_key(path)) if path else None
    return rec.get("device") if isinstance(rec, dict) else None


def attach(items: list) -> list:
    """Set ``from_device`` on each Library item that came from a phone."""
    data = _load()
    if not data:
        return items
    for item in items:
        rec = data.get(_key(item.get("path", "")))
        if rec is None and item.get("source"):
            rec = data.get(_key(item["source"]))
        if isinstance(rec, dict) and rec.get("device"):
            item["from_device"] = rec["device"]
    return items
