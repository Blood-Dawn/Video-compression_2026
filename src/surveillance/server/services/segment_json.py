"""The JSON shape of one segment as the dashboard shows it.

One reason to change: the response format.
"""

import json
from pathlib import Path
from urllib.parse import quote

from surveillance.server.services.segment_catalog import _segment_absolute_path


# Containers a browser <video> tag plays, so a segment row gets a play link.
_PLAYABLE_EXTS = {".mp4", ".webm", ".mov", ".avi"}


def _cpu_stats_for_dir(d: str, cpu_cache: dict):
    """cpu_stats.json of one db folder, read once per folder (None when absent).

    Author: Bloodawn (KheivenD), 2026-05-03 (per-clip CPU stats).
    """
    if d not in cpu_cache:
        stats_file = Path(d) / "cpu_stats.json"
        try:
            cpu_cache[d] = json.loads(stats_file.read_text()) if stats_file.exists() else None
        except (OSError, ValueError):
            cpu_cache[d] = None
    return cpu_cache[d]

_VIDEO_DIMS_CACHE: dict = {}


def _video_dims(path: Path):
    """(width, height, fps) read from the video file itself, or (None, None, None).

    Cached by path and mtime. Encrypted or missing files report unknown, never a
    guess: the dashboard's "raw size" figures are only shown when these are real.
    """
    try:
        st = path.stat()
    except OSError:
        return None, None, None
    key = (str(path), st.st_mtime_ns)
    hit = _VIDEO_DIMS_CACHE.get(key)
    if hit is not None:
        return hit
    dims = (None, None, None)
    if path.suffix.lower() in _PLAYABLE_EXTS:
        try:
            import cv2
            cap = cv2.VideoCapture(str(path))
            try:
                w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
                h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
            finally:
                cap.release()
            if w > 0 and h > 0 and fps > 0:
                dims = (w, h, round(fps, 3))
        except Exception:  # noqa: BLE001 - probing is best effort
            pass
    if len(_VIDEO_DIMS_CACHE) > 4000:
        _VIDEO_DIMS_CACHE.clear()
    _VIDEO_DIMS_CACHE[key] = dims
    return dims


def _segment_to_json(r, db_dir: str, cpu_cache: dict) -> dict:
    """One /api/segments row as the JSON object the dashboard expects."""
    abs_path = _segment_absolute_path(r[6], db_dir)
    playable_url = None
    if abs_path.exists() and abs_path.suffix.lower() in _PLAYABLE_EXTS:
        playable_url = f"/api/media?path={quote(str(abs_path))}"

    try:
        obj_classes = json.loads(r[10]) if r[10] else []
    except (TypeError, ValueError):
        obj_classes = []

    # None for every cpu_* field when no sampler ran for this folder.
    cpu_stats = _cpu_stats_for_dir(db_dir, cpu_cache) or {}

    width, height, fps = _video_dims(abs_path)
    return {
        "width":           width,
        "height":          height,
        "fps":             fps,
        "timestamp":       r[0],
        "camera_id":       r[1],
        "target_detected": bool(r[2]),
        "roi_count":       r[3],
        "file_size_kb":    round(r[4] / 1024, 1),
        "duration_s":      round(r[5], 1),
        "file_path":       r[6],
        "object_type":     r[7],
        "playable_url":    playable_url,
        "avg_sharpness":   r[8],
        "sharpness_label": r[9],
        "object_classes":  obj_classes,
        "dominant_color":  r[11],
        "scene_type":      r[12],
        "time_of_day":     r[13],
        "vehicle_count":   r[14],
        "person_count":    r[15],
        "pose_verified_person_count": r[16],
        "mode":            r[17],
        "codec":           r[18],
        "codec_requested": r[19],
        "crf":             r[20],
        "cpu_avg":         cpu_stats.get("avg"),
        "cpu_max":         cpu_stats.get("max"),
        "cpu_min":         cpu_stats.get("min"),
        "cpu_samples":     cpu_stats.get("samples"),
        "cpu_duration_s":  cpu_stats.get("duration_s"),
    }
