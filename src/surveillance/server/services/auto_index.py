"""
Index new recordings as they arrive, so searches are ready without a manual scan.

A background thread looks at the output folder (and any folder named in
SVCS_INDEX_FOLDERS) for videos that arrived since this was switched on:

* clips in metadata.db get their pictures indexed for Search by picture;
* finished videos get a Deep search scan, newest first.

Nothing is downloaded here: each half runs only when its models are installed.
A scan or index the user starts by hand goes first. Without a graphics card a
scan is several times slower than the video, so it uses half the CPU cores and
the newest recording is always taken next.

SVCS_AUTO_INDEX=1 or 0 forces the switch on or off (headless and Docker).
SVCS_INDEX_FOLDERS is a list of extra folders, separated like PATH.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from functools import lru_cache
from pathlib import Path

from surveillance.engine.onnx_runtime import gpu_provider
from surveillance.engine.search import model_files
from surveillance.engine.search.object_detector import DFineDetector, load_detector
from surveillance.media.video_formats import ALL_INGEST_EXTS
from surveillance.server.security.path_safety import is_too_broad_root
from surveillance.server.services import deep_search, known_vehicles, visual_search
from surveillance.server.services.gui_state_persist import get_auto_index_config, set_auto_index_config
from surveillance.storage import active_outputs
from surveillance.storage.db import deep_objects, vectors
from surveillance.storage.db.schema import initialize_database

log = logging.getLogger("svcs.auto_index")

POLL_SECONDS = 15
SETTLE_SECONDS = 30     # a file this long unchanged is taken to be finished
_PRUNE_SECONDS = 3600
_TRIES = 2
_SKIP_DIRS = {"hls", "decrypted"}

_lock = threading.Lock()
_wake = threading.Event()
_thread: threading.Thread | None = None
_status = {"running": False, "name": "", "waiting": 0, "error": ""}
_failed: dict[tuple[str, float], int] = {}     # (path, mtime) -> times it failed


class _Yield(Exception):
    """Stop this scan: the user wants the machine, or switched indexing off."""


def forced() -> bool | None:
    """True or False when SVCS_AUTO_INDEX decides, else None."""
    value = os.environ.get("SVCS_AUTO_INDEX", "").strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    return None


def enabled() -> bool:
    choice = forced()
    return get_auto_index_config().get("enabled", True) if choice is None else choice


def set_enabled(value: bool) -> None:
    """Switching it on starts from now; older videos are left for a manual scan."""
    config = get_auto_index_config()
    if value and not config.get("enabled", True):
        config["since"] = time.time()
    config["enabled"] = bool(value)
    set_auto_index_config(config)
    _wake.set()


def _since() -> float:
    config = get_auto_index_config()
    if "since" not in config:
        config["since"] = time.time()
        set_auto_index_config(config)
    return float(config["since"])


def extra_folders() -> list[Path]:
    raw = os.environ.get("SVCS_INDEX_FOLDERS", "")
    folders = [Path(part.strip()) for part in raw.split(os.pathsep) if part.strip()]
    return [f.resolve() for f in folders if f.is_dir() and not is_too_broad_root(f)]


def _output_dir() -> Path:
    from surveillance.server.services.db_helpers import _output_dir as configured
    return configured()


def _arrived(path: Path) -> tuple[float, float]:
    """(mtime, when it got here). A copied file can keep an old mtime."""
    info = path.stat()
    return info.st_mtime, max(info.st_mtime, info.st_ctime)


def _videos(folders: list[Path]):
    seen = set()
    for folder in folders:
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in _SKIP_DIRS]
            for name in files:
                if Path(name).suffix.lower() in ALL_INGEST_EXTS and not name.startswith("."):
                    path = (Path(root) / name).resolve()
                    if path not in seen:
                        seen.add(path)
                        yield path


def waiting_videos(db_path: Path, folders: list[Path], since: float,
                   now: float | None = None) -> list[Path]:
    """Finished videos still to be scanned, newest first."""
    now = time.time() if now is None else now
    # A path with a scan is done, even if the file there was later replaced by a
    # compressed copy of the same footage.
    scanned = {v["path"] for v in deep_objects.videos(db_path)}
    found = []
    for path in _videos(folders):
        try:
            mtime, arrived = _arrived(path)
            empty = not path.stat().st_size
        except OSError:
            continue
        if empty or arrived < since or now - mtime < SETTLE_SECONDS or active_outputs.is_active(path):
            continue
        if str(path) in scanned:
            continue
        if _failed.get((str(path), mtime), 0) >= _TRIES:
            continue
        found.append((arrived, path))
    return [path for _, path in sorted(found, reverse=True)]


def _busy_by_hand() -> bool:
    """Whether a scan, index or download the user started is running."""
    return deep_search.busy() or visual_search.busy()


def _progress(_seconds: float) -> None:
    if _busy_by_hand() or not enabled():
        raise _Yield


@lru_cache(maxsize=1)
def _detector() -> DFineDetector:
    if gpu_provider():
        return load_detector(model_files.detector_path(), model_files.vehicle_detector_path())
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return load_detector(model_files.detector_path(), model_files.vehicle_detector_path(),
                         options, quick_pieces=True)


def _new_clips(db_path: Path, since: float) -> list[tuple]:
    """Recorded clips not yet in Search by picture that arrived after ``since``."""
    new = []
    for row in vectors.pending(db_path, model_files.MODEL_ID):
        path = visual_search.resolve_clip(db_path, row[1])
        if path is not None and not active_outputs.is_active(path) and _arrived(path)[1] >= since:
            new.append(row)
    return new


def _index_pictures(db_path: Path, since: float) -> None:
    vectors.ensure_tables(db_path)
    for segment_id, file_path, duration in _new_clips(db_path, since):
        if _busy_by_hand() or not enabled():
            return
        with _lock:
            _status.update(running=True, name=Path(file_path).name)
        visual_search.index_clip(db_path, visual_search.get_model(), segment_id, file_path, duration)


def _scan(db_path: Path, path: Path) -> None:
    key = (str(path), path.stat().st_mtime)
    with _lock:
        _status.update(running=True, name=path.name)
    try:
        video_id = deep_search.scan_video(db_path, path, visual_search.get_model(), _detector(),
                                          known_vehicles.plate_reader(), _progress)
        # Still being written after all: throw the half scan away and come back.
        if path.is_file() and path.stat().st_mtime != key[1]:
            deep_objects.forget(db_path, video_id)
    except _Yield:
        return
    except ValueError as exc:      # not a readable video
        log.warning("Auto index could not read %s: %s", path.name, exc)
        _failed[key] = _TRIES
    except Exception:  # noqa: BLE001
        _failed[key] = _failed.get(key, 0) + 1
        raise


def state(db_path: Path, path: Path) -> str:
    """Where a video stands: "done" (also when nothing was in it), "failed",
    "pending", or "off" when nothing is going to scan it."""
    path = Path(path).resolve()
    deep_objects.ensure_tables(db_path)
    if any(v["path"] == str(path) for v in deep_objects.videos(db_path)):
        return "done"
    if not (enabled() and deep_search.installed()):
        return "off"
    try:
        mtime, arrived = _arrived(path)
    except OSError:
        return "failed"
    if _failed.get((str(path), mtime), 0) >= _TRIES:
        return "failed"
    return "pending" if arrived >= _since() else "off"


def run_once() -> bool:
    """Index new clips and scan one new video. True when more videos wait."""
    if not enabled() or _busy_by_hand():
        return False
    since = _since()
    pictures, deep = model_files.installed(), deep_search.installed()
    if not (pictures or deep):
        return False
    output = _output_dir()
    folders = [f for f in (output, *extra_folders()) if f.is_dir()]
    if not folders:
        return False
    db_path = (output / "metadata.db").resolve()
    output.mkdir(parents=True, exist_ok=True)
    initialize_database(db_path)
    deep_objects.ensure_tables(db_path)
    if pictures:
        _index_pictures(db_path, since)
    if not deep or _busy_by_hand():
        return False
    todo = waiting_videos(db_path, folders, since)
    with _lock:
        _status["waiting"] = len(todo)
    if not todo:
        return False
    _scan(db_path, todo[0])
    with _lock:
        _status["waiting"] = len(todo) - 1
    return len(todo) > 1 and not _busy_by_hand()


def _loop(stop: threading.Event) -> None:
    pruned = 0.0
    while not stop.is_set():
        more = False
        try:
            more = run_once()
            with _lock:
                _status["error"] = ""
            # A busy camera leaves many pictures per video: drop those of videos
            # that retention or the user has deleted, even if nobody is looking.
            if enabled() and time.time() - pruned > _PRUNE_SECONDS:
                pruned = time.time()
                deep_search.forget_deleted((_output_dir() / "metadata.db").resolve())
        except Exception:  # noqa: BLE001 - the thread must outlive a bad file
            log.exception("Auto index failed")
            with _lock:
                _status["error"] = "Automatic indexing hit a problem, see the server log"
        with _lock:
            _status["running"] = False
        if not more:
            _wake.wait(POLL_SECONDS)
            _wake.clear()


def start() -> None:
    """Start the background thread once. It idles until there is work."""
    global _thread
    with _lock:
        if _thread and _thread.is_alive():
            return
        _thread = threading.Thread(target=_loop, args=(threading.Event(),),
                                   name="auto-index", daemon=True)
        _thread.start()


def status() -> dict:
    with _lock:
        snapshot = dict(_status)
    return {**snapshot, "enabled": enabled(), "locked": forced() is not None,
            "gpu": gpu_provider() is not None}
