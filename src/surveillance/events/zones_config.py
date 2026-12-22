"""
src/surveillance/events/zones_config.py - per-camera zones and behavior-event config
(R5 TASKS 5.6 + 5.7).

One JSON file in the app-data dir holds, per camera id:

    {
      "exclude": [[x1,y1,x2,y2], ...],       # ignore motion here (5.6)
      "lines":   [{"id": "gate", "line": [x1,y1,x2,y2]}, ...],   # 5.7
      "zones":   [{"id": "door", "rect": [x1,y1,x2,y2]}, ...],   # loiter 5.7
      "loiter_s": 30.0,
      "class_filter": ["person"]             # empty = all classes
    }

All geometry is NORMALIZED (0..1 of frame size) so a config survives
resolution changes. Exclude zones serve BOTH goals from the R5 spec: they
cut false events AND shrink files, because a region dropped here never
reaches the ROI encoder as foreground.

Lives in utils (not gui/services) because the PIPELINE reads it per run and
the core must not import the GUI layer.

Author: Bloodawn (KheivenD), 2026-08-17 (R5 TASKS 5.6/5.7).
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from pathlib import Path

log = logging.getLogger(__name__)

from surveillance.storage.paths import state_file

_FILE_NAME = "zones_config.json"
_lock = threading.Lock()


def _config_path(path_override: Path | None = None) -> Path:
    return Path(path_override) if path_override else state_file(_FILE_NAME)


def _load_all(path_override: Path | None = None, *, quarantine: bool = False) -> dict:
    """Every camera's config. A missing file is empty.

    An unreadable or corrupt file is logged. With quarantine (the save path)
    it is moved aside to zones_config.json.bad first, so the next save cannot
    silently replace every other camera's zones with one camera's.
    """
    p = _config_path(path_override)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        data = None
        reason = exc
    else:
        reason = "top level is not an object"
    if isinstance(data, dict):
        return data
    log.warning("Zones config %s is unreadable (%s).", p, reason)
    if quarantine:
        bad = p.with_name(p.name + ".bad")
        try:
            os.replace(p, bad)
            log.warning("Kept the unreadable zones config as %s and started a new one.", bad)
        except OSError as exc:
            raise OSError(f"zones config {p} is unreadable and could not be moved aside: {exc}") from exc
    return {}


def _write_atomic(p: Path, text: str) -> None:
    """Write text to p through a temp file in the same folder and a rename,
    so a crash or full disk never leaves a half-written config."""
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_camera_config(camera_id: str, path_override: Path | None = None) -> dict:
    """The stored config for one camera, with every key defaulted."""
    cfg = _load_all(path_override).get(str(camera_id), {})
    return {
        "exclude": list(cfg.get("exclude", [])),
        "lines": list(cfg.get("lines", [])),
        "zones": list(cfg.get("zones", [])),
        "loiter_s": float(cfg.get("loiter_s", 30.0)),
        "class_filter": list(cfg.get("class_filter", [])),
    }


def _clamp01(v):
    try:
        return min(1.0, max(0.0, float(v)))
    except (TypeError, ValueError):
        return None


def _quad(vals):
    """Four values clamped into 0..1, or None when the shape is wrong."""
    if not isinstance(vals, (list, tuple)) or len(vals) != 4:
        return None
    out = [_clamp01(v) for v in vals]
    return None if None in out else out


def _clean_named(items, geometry_key: str) -> list:
    """Keep entries that have a non-blank id and a valid four value geometry."""
    kept = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        q = _quad(item.get(geometry_key))
        if q and str(item.get("id", "")).strip():
            kept.append({"id": str(item["id"]).strip(), geometry_key: q})
    return kept


def _clean_config(cfg: dict) -> dict:
    """Validated shape of one camera's config: junk entries are dropped."""
    try:
        loiter = min(3600.0, max(1.0, float(cfg.get("loiter_s", 30.0))))
    except (TypeError, ValueError):
        loiter = 30.0
    return {
        "exclude": [q for q in (_quad(r) for r in cfg.get("exclude", []) or []) if q],
        "lines": _clean_named(cfg.get("lines"), "line"),
        "zones": _clean_named(cfg.get("zones"), "rect"),
        "loiter_s": loiter,
        "class_filter": [str(c).strip().lower()
                         for c in (cfg.get("class_filter") or [])
                         if str(c).strip()][:20],
    }


def save_camera_config(camera_id: str, cfg: dict,
                       path_override: Path | None = None) -> dict:
    """Validate + persist one camera's config. Returns the stored shape.

    Geometry values are clamped into 0..1; junk entries are dropped rather
    than stored, so the pipeline never has to defend against them again.
    """
    clean = _clean_config(cfg)

    with _lock:
        data = _load_all(path_override, quarantine=True)
        data[str(camera_id)] = clean
        p = _config_path(path_override)
        p.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(p, json.dumps(data, indent=2))
    return clean


def filter_regions(regions, exclude_rects, frame_w: int, frame_h: int):
    """Drop regions whose CENTER lies inside any normalized exclude rect.

    ``regions`` carry pixel-space .x/.y/.w/.h (the pipeline's Region shape).
    A region dropped here never becomes foreground: no event, no ROI bits,
    which is the 5.6 double win (fewer false alerts AND smaller files).
    """
    if not exclude_rects or frame_w <= 0 or frame_h <= 0:
        return list(regions)
    kept = []
    for r in regions:
        cx = (r.x + r.w / 2.0) / float(frame_w)
        cy = (r.y + r.h / 2.0) / float(frame_h)
        excluded = False
        for rect in exclude_rects:
            x1, y1, x2, y2 = rect
            if min(x1, x2) <= cx <= max(x1, x2) and min(y1, y2) <= cy <= max(y1, y2):
                excluded = True
                break
        if not excluded:
            kept.append(r)
    return kept
