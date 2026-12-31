"""
Deep search: go through a chosen video again and find a particular car or person.

Recording and compression are not involved. A scan reads one finished video,
stores every car, person and pet it saw, and searches run over those rows.
Scans and the model download run one at a time on a background thread.
"""
from __future__ import annotations

import logging
import re
import subprocess
import threading
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from surveillance.engine.search import (colors, deep_scan, match_strength, model_files,
                                       still_scene)
from surveillance.engine.search.object_detector import DFineDetector, load_detector
from surveillance.engine.search.tracks import VEHICLES
from surveillance.media.ffmpeg import LOCAL_INPUT_PROTOCOLS, ffprobe_path
from surveillance.media.video_formats import ALL_INGEST_EXTS
from surveillance.server.security.path_safety import allowed_media_roots, is_path_allowed
from surveillance.server.services import deep_vectors, known_vehicles, visual_search
from surveillance.storage.db import deep_objects, plates
from surveillance.storage.db.schema import initialize_database

log = logging.getLogger("svcs.deep_search")

KINDS = {"person": ("person",), "vehicle": (*VEHICLES, "motorcycle"), "car": ("car",),
         "truck": ("truck",), "bus": ("bus",), "motorcycle": ("motorcycle",),
         "bicycle": ("bicycle",), "animal": ("dog", "cat")}
COLOR_PARTS = ("body", "top", "legs")
_COLOR_SHARE = 0.3      # how much of the car, shirt or legs must be that colour
_EMBEDDED_VIEWS = 2
_THUMB_HEIGHT = 240
_lock = threading.Lock()
_stop = threading.Event()
_job: dict = {"running": False, "kind": "", "name": "", "done": 0.0, "total": 0.0,
              "error": "", "video_id": None}


class Cancelled(Exception):
    """The user stopped the scan."""


def installed() -> bool:
    return model_files.installed() and model_files.detector_path().is_file()


def upgrade_available() -> bool:
    """Search works, but the newer vehicle detector has not been downloaded."""
    return installed() and not model_files.vehicle_detector_path().is_file()


def missing_mb() -> int:
    missing = 0 if model_files.installed() else model_files.TOTAL_BYTES
    if not model_files.detector_path().is_file():
        missing += model_files.DETECTOR_BYTES
    if not model_files.vehicle_detector_path().is_file():
        missing += model_files.VEHICLE_BYTES
    return missing // 1_000_000


@lru_cache(maxsize=1)
def _detector() -> DFineDetector:
    return load_detector(model_files.detector_path(), model_files.vehicle_detector_path(),
                         quick_pieces=True)


def resolve_video(raw: str) -> Path | None:
    """The video on disk, or None when it is not a video in the media folders."""
    path = Path(raw)
    if not raw or path.suffix.lower() not in ALL_INGEST_EXTS:
        return None
    if not path.is_file() or not is_path_allowed(path, allowed_media_roots()):
        return None
    return path.resolve()


def video_seconds(path: Path) -> float:
    """The video's length, or 0 when FFmpeg does not say."""
    cmd = [ffprobe_path(), "-v", "error", *LOCAL_INPUT_PROTOCOLS, "-show_entries",
           "format=duration", "-of", "csv=p=0", str(path)]
    try:
        return float(subprocess.run(cmd, capture_output=True, timeout=30, text=True).stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def _jpeg(image: np.ndarray) -> bytes:
    height, width = image.shape[:2]
    if height > _THUMB_HEIGHT:
        image = cv2.resize(image, (max(width * _THUMB_HEIGHT // height, 1), _THUMB_HEIGHT),
                           interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


def _plate_of(track, reader) -> str | None:
    if reader is None or track.name not in VEHICLES:
        return None
    found = known_vehicles.agreed_plates(reader, [(v.seconds, v.image) for v in track.views])
    return found[0][0] if found else None


def _row(track, model, reader) -> dict:
    vectors = model.embed_images([v.image for v in track.views[:_EMBEDDED_VIEWS]])
    return {"name": track.name, "first_s": round(track.first, 1), "last_s": round(track.last, 1),
            "moved": track.moved, "box": [round(v, 4) for v in track.views[0].box],
            "colors": colors.average([colors.regions(track.name, v.image) for v in track.views]),
            "plate": _plate_of(track, reader), "vec": vectors.astype(np.float16).tobytes(),
            "thumb": _jpeg(track.views[0].image), "path": track.path}


def scan_video(db_path, path: Path, model, detector, reader=None,
               progress=lambda seconds: None) -> int:
    """Scan one video and store what was seen. Returns its id."""
    initialize_database(db_path)
    deep_objects.ensure_tables(db_path)
    duration = video_seconds(path)
    tracks = deep_scan.scan(path, detector, progress)
    picture = still_scene.load(path)
    stills = [] if picture is None else deep_scan.only_in_picture(picture, detector, tracks, duration)
    rows = []
    for track in tracks + stills:
        progress(duration)      # lets a cancel land between objects
        rows.append({**_row(track, model, reader), "from_still": track in stills})
    now = datetime.now().isoformat(timespec="seconds")
    return deep_objects.save(db_path, str(path), duration, now, rows)


def _progress(seconds: float) -> None:
    if _stop.is_set():
        raise Cancelled
    with _lock:
        _job["done"] = seconds


def _count_bytes(count: int) -> None:
    with _lock:
        _job["done"] += count


def _run(work) -> None:
    try:
        work()
    except Cancelled:
        pass
    except ValueError as exc:
        log.warning("Deep search could not read the video: %s", exc)
        with _lock:
            _job["error"] = "That video could not be read"
    except Exception:  # noqa: BLE001
        log.exception("Deep search job failed")
        with _lock:
            _job["error"] = "The job stopped early, see the server log"
    finally:
        with _lock:
            _job["running"] = False


def _start(kind: str, name: str, total: float, work) -> bool:
    """Run ``work`` on a thread unless a job is already running."""
    with _lock:
        if _job["running"]:
            return False
        _job.update(running=True, kind=kind, name=name, done=0.0, total=total, error="",
                    video_id=None)
        _stop.clear()
    threading.Thread(target=_run, args=(work,), name=f"deep-{kind}", daemon=True).start()
    return True


def start_scan(db_path: Path, path: Path) -> bool:
    def work():
        video_id = scan_video(db_path, path, visual_search.get_model(), _detector(),
                              known_vehicles.plate_reader(), _progress)
        with _lock:
            _job["video_id"] = video_id

    return _start("scan", path.name, video_seconds(path), work)


def start_download() -> bool:
    def work():
        model_files.download(progress=_count_bytes)
        model_files.download_detector(progress=_count_bytes)
        model_files.download_vehicle_detector(progress=_count_bytes)
        _detector.cache_clear()     # the next scan picks up what has arrived

    total = model_files.TOTAL_BYTES + model_files.DETECTOR_BYTES + model_files.VEHICLE_BYTES
    return _start("download", "", total, work)


def cancel() -> None:
    _stop.set()


def busy() -> bool:
    with _lock:
        return _job["running"]


def forget_deleted(db_path: Path) -> None:
    """Drop the scans of videos that have been deleted."""
    if db_path.exists():
        deep_objects.ensure_tables(db_path)
        _visible_videos(db_path)


def _visible_videos(db_path) -> dict[int, dict]:
    """Scanned videos that can be opened now. A scan whose file was deleted or
    encrypted is dropped, pictures and all. One on a detached drive is kept."""
    shown = {}
    for video in deep_objects.videos(db_path):
        path = Path(video["path"])
        if resolve_video(video["path"]) is not None:
            shown[video["id"]] = {**video, "file": path.name}
        elif path.parent.is_dir() and not path.is_file():
            deep_objects.forget(db_path, video["id"])
    return shown


def status(db_path: Path | None) -> dict:
    with _lock:
        job = dict(_job)
    videos = []
    if db_path and db_path.exists():
        deep_objects.ensure_tables(db_path)
        videos = list(_visible_videos(db_path).values())
    return {"installed": installed(), "upgrade": upgrade_available(),
            "download_mb": missing_mb(), "job": job, "videos": videos}


_MOTION_WORDS = {"still": r"parked|stationary|stopped|motionless|not moving",
                 "moving": r"moving|driving|walking|running"}


def movement_in(text: str) -> str:
    """"still" or "moving" when a description says so, else ""."""
    # "not moving" is tried first: it holds the word "moving".
    for movement, words in _MOTION_WORDS.items():
        if re.search(rf"\b(?:{words})\b", text.lower()):
            return movement
    return ""


def _with_movement(asked: dict) -> dict:
    """"parked truck" means the ones that stayed put, unless the menu says otherwise."""
    if asked.get("movement") or asked.get("like"):
        return asked
    return {**asked, "movement": movement_in(asked.get("q") or "")}


def _colour_share(item: dict, wanted: dict[str, str]) -> float | None:
    """How strongly the asked colours show, or None when one is missing."""
    total = 0.0
    for part, color in wanted.items():
        share = item["colors"].get(part, {}).get(color, 0.0)
        if share < _COLOR_SHARE:
            return None
        total += share
    return total / max(len(wanted), 1)


def _passes(item: dict, asked: dict) -> bool:
    if asked.get("kind") and item["name"] not in KINDS[asked["kind"]]:
        return False
    if asked.get("movement") and bool(item["moved"]) != (asked["movement"] == "moving"):
        return False
    if asked.get("plate"):
        key = plates.plate_key(asked["plate"])
        if not key or key not in plates.plate_key(item["plate"] or ""):
            return False
    # An appearance counts when any part of it falls inside the asked seconds.
    if asked.get("from_s") is not None and item["last_s"] < asked["from_s"]:
        return False
    return asked.get("to_s") is None or item["first_s"] <= asked["to_s"]


@lru_cache(maxsize=1)
def _generic_vectors(model) -> np.ndarray:
    return np.stack([visual_search.phrase_vector(model, p) for p in match_strength.GENERIC_PHRASES])


def _rank(items: list[dict], db_path, model, asked: dict) -> list[tuple[bool, float, dict]] | None:
    """(strong, score, item) against a picked object ("find similar") or a
    description, or None when neither was given."""
    text = (asked.get("q") or "").lower()
    if not (asked.get("like") or text):
        return None
    table = deep_vectors.current(db_path)
    if asked.get("like"):
        picked = deep_objects.objects(db_path, object_id=asked["like"])
        row = table.rows([asked["like"]])[0]
        if picked and row >= 0:
            query = table.views[row, 0]
            items = [item for item in items if item["id"] != asked["like"]]
            items, rows = _held(table, items)
            scores = table.similarity(rows, query[None]).max(axis=(1, 2))
            return [(match_strength.same_group(item["name"], picked[0]["name"]), score, item)
                    for item, score in zip(items, scores.tolist())]
    if not text:
        return None
    loaded = model()
    query = visual_search.phrase_vector(loaded, text)
    kinds = match_strength.plain_kinds(text)
    targets = query[None] if kinds is not None else np.concatenate(
        [query[None], _generic_vectors(loaded)])
    items, rows = _held(table, items)
    similar = table.similarity(rows, targets)
    strong = ([item["name"] in kinds for item in items] if kinds is not None
              else match_strength.leads(similar[..., 0], similar[..., 1:]).tolist())
    return list(zip(strong, similar[..., 0].max(axis=1).tolist(), items))


def _held(table, items: list[dict]) -> tuple[list[dict], np.ndarray]:
    """The items whose vectors are in ``table``, and where. One scanned between
    reading the two is left for the next search."""
    rows = table.rows([item["id"] for item in items])
    return [item for item, row in zip(items, rows) if row >= 0], rows[rows >= 0]


def _filtered(db_path, videos: dict, asked: dict) -> list[tuple[bool, float, dict]]:
    """(strong, colour share, item) for every appearance the filters let through."""
    wanted = asked.get("colors") or {}
    found = []
    for item in deep_objects.objects(db_path, asked.get("video_id")):
        share = _colour_share(item, wanted)
        if item["video_id"] in videos and share is not None and _passes(item, asked):
            found.append((True, share, item))
    return found


def _result(item: dict, strong: bool, video: dict) -> dict:
    return {**item, "weak": not strong, "file": video["file"], "path": video["path"]}


def search(db_path: Path, asked: dict, model=visual_search.get_model, limit: int = 60) -> dict:
    """Appearances that pass the chosen filters. With a description or a picked
    object they are ordered closest first and weak matches are left out unless
    ``asked["weak"]`` is set, otherwise they are in the order seen."""
    deep_objects.ensure_tables(db_path)
    videos = _visible_videos(db_path)
    asked = _with_movement(asked)
    found = _filtered(db_path, videos, asked)
    ranked = _rank([item for _, _, item in found], db_path, model, asked)
    if ranked is not None:
        found = ranked
    if ranked is not None or asked.get("colors"):
        found.sort(key=lambda row: row[:2], reverse=True)
    weak = sum(not strong for strong, _, _ in found)
    if not asked.get("weak"):
        found = [row for row in found if row[0]]
    results = [_result(item, strong, videos[item["video_id"]]) for strong, _, item in found[:limit]]
    return {"total": len(found), "weak": weak, "ranked": ranked is not None, "results": results}
