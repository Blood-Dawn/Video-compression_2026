"""
Which vehicles were seen, by license plate.

Recording is never changed by this: clips are only read after they are saved.
Looks are not used to tell vehicles apart, because on real footage two similar
cars score as close as two views of one car. A plate counts when at least two
pictures from a clip agree on it.
"""
from __future__ import annotations

import logging
import subprocess
import threading
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

import cv2

from surveillance.engine.search.frames import sample_frames
from surveillance.server.services.visual_search import resolve_clip
from surveillance.storage.db import plates
from surveillance.storage.db.schema import initialize_database

log = logging.getLogger("svcs.known_vehicles")

_VEHICLES = {"car", "truck", "bus", "motorcycle"}
_EVERY_SECONDS = 0.5      # a car can pass a gate in a few seconds
_MAX_FRAMES = 240
_WIDTH = 1920             # plate characters are small, so keep the pixels
_MIN_VEHICLE_WIDTH = 80
_MIN_VOTES = 2
_MIN_CONFIDENCE = 0.9      # the default Frigate uses for plate reads
_lock = threading.Lock()
_job: dict = {"running": False, "done": 0, "total": 0, "error": ""}


@lru_cache(maxsize=1)
def _reader():
    from surveillance.engine.enhancement.plate_reader import PlateReader
    return PlateReader()


@lru_cache(maxsize=1)
def _detector():
    from surveillance.engine.detection.onnx_backend import YoloOnnxDetector
    detector = YoloOnnxDetector()
    return detector if detector.available else None


def forget_reader() -> None:
    """Build a new reader next time, after the plate model choice changes."""
    _reader.cache_clear()


def reader_ready() -> bool:
    """Whether the plate reader and both detectors are installed."""
    try:
        reader = _reader()
        ready = (reader.ocr_backend_name == "onnx-alpr" and reader.ocr_available
                 and reader.status()["plate_detector"])
    except Exception as exc:  # noqa: BLE001
        log.warning("Plate reader unavailable: %s", exc)
        ready = False
    if not ready:
        _reader.cache_clear()  # an install may finish while the app runs
    return bool(ready) and _detector() is not None


def plate_reader():
    """The shared reader when plate reading is installed, else None."""
    return _reader() if reader_ready() else None


def _vehicle_crops(frames, detector):
    for seconds, frame in frames:
        for found in detector.infer(frame):
            x1, y1, x2, y2 = found.xyxy
            if found.class_name in _VEHICLES and x2 - x1 >= _MIN_VEHICLE_WIDTH:
                yield seconds, frame[max(y1, 0):y2, max(x1, 0):x2]


def read_clip(path: Path, duration: float, reader, detector) -> list[tuple[str, float, float]]:
    """(plate, first second seen, mean confidence) for each plate in one clip."""
    frames = sample_frames(path, duration, every=_EVERY_SECONDS, limit=_MAX_FRAMES, width=_WIDTH)
    return agreed_plates(reader, _vehicle_crops(frames, detector))


def agreed_plates(reader, crops) -> list[tuple[str, float, float]]:
    """(plate, first second seen, mean confidence) for each plate that at least
    two of the (seconds, picture) crops agree on."""
    votes: dict[str, list] = defaultdict(list)
    for seconds, crop in crops:
        for text, confidence in reader.read_images([crop])[0]:
            votes[plates.plate_key(text)].append((confidence, seconds, text))
    found = []
    for reads in votes.values():
        mean = sum(confidence for confidence, _, _ in reads) / len(reads)
        if len({seconds for _, seconds, _ in reads}) >= _MIN_VOTES and mean >= _MIN_CONFIDENCE:
            first = min(seconds for _, seconds, _ in reads)
            found.append((max(reads)[2], first, round(mean, 3)))
    return found


def scan_clip(db_path, segment_id: int, file_path: str, duration: float, reader, detector) -> None:
    path = resolve_clip(db_path, file_path)
    if path is None:
        return  # left pending: a removed drive may come back
    try:
        rows = read_clip(path, duration, reader, detector)
    except (OSError, subprocess.SubprocessError, cv2.error) as exc:
        log.warning("Could not read plates from %s: %s", path.name, exc)
        rows = []
    plates.save(db_path, segment_id, rows)


def scan_pending(db_path, reader, detector, step=lambda: None) -> None:
    initialize_database(db_path)
    plates.ensure_tables(db_path)
    plates.prune(db_path)
    todo = plates.pending(db_path)
    with _lock:
        _job.update(total=len(todo))
    for segment_id, file_path, duration in todo:
        scan_clip(db_path, segment_id, file_path, duration, reader, detector)
        step()


def _count_clip() -> None:
    with _lock:
        _job["done"] += 1


def _run(db_path) -> None:
    try:
        scan_pending(db_path, _reader(), _detector(), _count_clip)
    except Exception:  # noqa: BLE001
        log.exception("Plate scan failed")
        with _lock:
            _job["error"] = "The scan stopped early, see the server log"
    finally:
        with _lock:
            _job["running"] = False


def start_scan(db_path: str | Path) -> bool:
    """Read the clips that have not been read, unless that is already running."""
    with _lock:
        if _job["running"]:
            return False
        _job.update(running=True, done=0, total=0, error="")
    threading.Thread(target=_run, args=(db_path,), name="plate-scan", daemon=True).start()
    return True


def job() -> dict:
    with _lock:
        return dict(_job)
