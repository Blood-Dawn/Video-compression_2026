"""
Bring Frigate footage into SVCS so Deep search can look through it.

Frigate records and removes its own recordings. This only reads them: each
finished review item (a stretch with something in it) and each export is copied
into ``<output>/frigate/``, where automatic indexing scans it for Deep search,
and, when the switch is on, it is compressed afterwards. Compression replaces SVCS's copy only, never anything of Frigate's.

Settings come from the environment (the Home Assistant add-on writes them from
its options). Nothing runs unless SVCS_FRIGATE_URL is set.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from surveillance.server.services.frigate_client import FrigateClient, FrigateError
from surveillance.storage import box_track
from surveillance.storage.private_json import write_private_json

log = logging.getLogger("svcs.frigate")

_PADDING_S = 2
_MAX_CLIP_S = 900       # a car that sits for hours must not become one huge clip
_MAX_TRIES = 3
_DAY = 86400
_thread: threading.Thread | None = None
_stop = threading.Event()


def _words(value: str) -> str:
    return ",".join(word.strip() for word in value.split(",") if word.strip())


def _number(value: str, default: int, low: int, high: int) -> int:
    try:
        return min(max(int(value), low), high)
    except ValueError:
        return default


def _flag(value: str, default: bool) -> bool:
    value = value.strip().lower()
    return default if not value else value in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    url: str
    user: str = ""
    password: str = ""
    verify_tls: bool = True
    cameras: str = ""
    labels: str = ""
    poll_seconds: int = 60
    backfill_hours: int = 24
    exports: bool = True
    keep_days: int = 30
    compress: bool = False
    compress_hours: str = ""
    download_models: bool = False

    @classmethod
    def from_env(cls, env=None) -> "Settings | None":
        env = os.environ if env is None else env

        def get(name: str) -> str:
            return env.get(f"SVCS_FRIGATE_{name}", "").strip()

        if not get("URL"):
            return None
        return cls(
            url=get("URL"), user=get("USER"),
            password=env.get("SVCS_FRIGATE_PASSWORD", ""),
            verify_tls=_flag(get("VERIFY_TLS"), True),
            cameras=_words(get("CAMERAS")), labels=_words(get("LABELS")),
            poll_seconds=_number(get("POLL_SECONDS"), 60, 10, 3600),
            backfill_hours=_number(get("BACKFILL_HOURS"), 24, 0, 24 * 90),
            exports=_flag(get("EXPORTS"), True),
            keep_days=_number(get("KEEP_DAYS"), 30, 0, 3650),
            compress=_flag(get("COMPRESS"), False),
            compress_hours=get("COMPRESS_HOURS"),
            download_models=_flag(get("DOWNLOAD_MODELS"), False))


def in_hours(window: str, now: datetime) -> bool:
    """True inside "HH:MM-HH:MM" (may cross midnight). Empty means always.
    A window that cannot be read means never, so a typo cannot load a small box
    at noon."""
    if not window.strip():
        return True
    found = re.fullmatch(r"\s*(\d{1,2}):(\d\d)\s*-\s*(\d{1,2}):(\d\d)\s*", window)
    if not found:
        return False
    start_h, start_m, end_h, end_m = map(int, found.groups())
    start, end, minute = start_h * 60 + start_m, end_h * 60 + end_m, now.hour * 60 + now.minute
    if start <= end:
        return start <= minute < end
    return minute >= start or minute < end


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(text))[:40]


def _clip_name(camera: str, start: float, ident: str) -> str:
    stamp = datetime.fromtimestamp(start).strftime("%Y%m%d-%H%M%S")
    return f"{_safe(camera)}_{stamp}_{_safe(ident)[-8:]}.mp4"


def _read_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


class Bridge:
    """One connection to Frigate and the record of what has been brought over.

    ``index(path)`` returns True once search is finished with the clip, False
    while it still waits. ``compress(path)`` returns the smaller file, or None when the
    copy stays as it is.
    """

    def __init__(self, settings: Settings, output_dir: Path, client, index, compress,
                 clock=time.time):
        self.settings = settings
        self.client = client
        self.root = Path(output_dir) / "frigate"
        self._index, self._compress, self._clock = index, compress, clock
        self._state_file = self.root / "state.json"
        state = _read_state(self._state_file)
        self.since = state.get("since") or clock() - settings.backfill_hours * 3600
        self.clips: dict[str, dict] = state.get("clips", {})
        # Exports never to fetch (again). None until Frigate has listed them once.
        self.skip_exports: list[str] | None = state.get("skip_exports")

    def _save(self) -> None:
        write_private_json(self._state_file, {"since": self.since, "clips": self.clips,
                                              "skip_exports": self.skip_exports})

    # -- fetching ----------------------------------------------------------

    def _fetch(self, ident: str, camera: str, start: float, path: str, end: float) -> bool:
        """Copy one clip. False means Frigate should be asked again."""
        record = self.clips.setdefault(ident, {"tries": 0, "end": end, "path": ""})
        if record["path"] or record["tries"] >= _MAX_TRIES:
            return True
        dest = self.root / _safe(camera) / _clip_name(camera, start, ident)
        try:
            self.client.download(path, dest)
        except FrigateError as exc:
            if exc.status == 0:
                raise           # Frigate is away: not this clip's fault
            record["tries"] += 1
            log.warning("Could not fetch a %s clip: %s", camera, exc)
            return record["tries"] >= _MAX_TRIES
        record.update(path=str(dest.resolve()), indexed=False, compressed=False)
        log.info("Fetched %s", dest.name)
        self._save()
        return True

    def fetch_reviews(self) -> None:
        # No page limit on purpose. Frigate lists alerts first and newest first,
        # with no way to ask for oldest first, so a page would skip the rest.
        items = self.client.json("/api/review", after=self.since,
                                 cameras=self.settings.cameras,
                                 labels=self.settings.labels)
        newest, retry_from = self.since, None
        for item in sorted(items, key=lambda entry: entry["start_time"]):
            if _stop.is_set():
                return          # ``since`` stays; what is here is not fetched again
            end = item.get("end_time")
            if end is None:
                continue        # still happening; it matches again once it ends
            start = item["start_time"] - _PADDING_S
            stop = min(end + _PADDING_S, start + _MAX_CLIP_S)
            camera = urllib.parse.quote(str(item["camera"]), safe="")
            path = f"/api/{camera}/start/{start:.3f}/end/{stop:.3f}/clip.mp4"
            if self._fetch(f"review-{item['id']}", item["camera"], start, path, end):
                newest = max(newest, end)
            else:
                retry_from = min(retry_from or end, end)
        # Frigate returns items that END after ``since``, so stay before a failure.
        self.since = newest if retry_from is None else min(newest, retry_from - 1)

    def fetch_exports(self) -> None:
        """Copy each export once.

        Frigate dates an export by when its footage starts, not by when it was
        made. So age only counts the first time the list is read; an export that
        appears later is wanted however old its footage is.
        """
        listed = {f"export-{item['id']}": item
                  for item in self.client.json("/api/exports")}
        if self.skip_exports is None:
            self.skip_exports = self._too_old(listed)
        skip = set(self.skip_exports) & set(listed)     # forget deleted exports
        for ident, item in listed.items():
            if _stop.is_set():
                break
            if ident not in skip and self._fetch_export(ident, item):
                skip.add(ident)
        self.skip_exports = sorted(skip)

    def _too_old(self, listed: dict[str, dict]) -> list[str]:
        oldest = self._clock() - self.settings.backfill_hours * 3600
        return [ident for ident, item in listed.items()
                if ident not in self.clips and float(item.get("date") or oldest) < oldest]

    def _fetch_export(self, ident: str, item: dict) -> bool:
        """True once this export needs no further look."""
        cameras = self.settings.cameras.split(",") if self.settings.cameras else []
        name = Path(str(item.get("video_path", ""))).name
        if item.get("in_progress") or not name.lower().endswith(".mp4") \
                or (cameras and item.get("camera") not in cameras):
            return False
        made = float(item.get("date") or self._clock())
        # keep_days counts from the day SVCS copied it.
        return self._fetch(ident, item["camera"], made,
                           f"/exports/{urllib.parse.quote(name)}", self._clock())

    # -- searching and compressing ----------------------------------------

    def _waiting(self, key: str) -> list[dict]:
        return [record for record in self.clips.values()
                if record["path"] and not record.get(key) and Path(record["path"]).is_file()]

    def index_new(self) -> None:
        for record in self._waiting("indexed"):
            if _stop.is_set():
                return
            if self._index(Path(record["path"])):
                record["indexed"] = True
                self._save()

    def compress_new(self) -> None:
        if not self.settings.compress:
            return
        for record in self._waiting("compressed"):
            if _stop.is_set() or not in_hours(self.settings.compress_hours,
                                              datetime.fromtimestamp(self._clock())):
                return
            if not record.get("indexed"):
                continue        # search reads the original first
            smaller = self._compress(Path(record["path"]))
            record["compressed"] = True
            if smaller is not None:
                record["path"] = str(smaller)
            self._save()

    # -- tidying -----------------------------------------------------------

    def expire(self) -> None:
        """Delete SVCS's copies past keep_days, and forget finished records."""
        now = self._clock()
        for ident, record in list(self.clips.items()):
            age = now - record["end"]
            if self.settings.keep_days and record["path"] \
                    and age > self.settings.keep_days * _DAY:
                clip = Path(record["path"])
                box_track.remove(clip)
                for name in (clip.name, clip.name + ".ingested", clip.name + ".processing"):
                    clip.with_name(name).unlink(missing_ok=True)
                record.update(path="", tries=_MAX_TRIES)
            # A record is only needed while Frigate could still offer the item.
            gone = not record["path"] or not Path(record["path"]).is_file()
            if gone and record["end"] < self.since - _DAY \
                    and age > self.settings.backfill_hours * 3600 + _DAY:
                del self.clips[ident]

    def run_once(self) -> None:
        try:
            self.fetch_reviews()
            if self.settings.exports:
                self.fetch_exports()
        finally:
            # Clips already here are handled even while Frigate is away.
            self.expire()
            self._save()
            self.index_new()
            self.compress_new()


def _searchable(db_path: Path, path: Path, download_models: bool) -> bool:
    """True once automatic indexing is finished with this clip.

    The indexer does the scanning. It does not download models, so that is
    asked for here.
    """
    from surveillance.server.services import auto_index, deep_search

    state = auto_index.state(db_path, path)
    if state == "off" and download_models and not deep_search.installed() \
            and not deep_search.status(None)["job"]["running"]:
        log.info("Downloading the Deep search models (once)")
        deep_search.start_download()
    if state == "failed":
        log.warning("Deep search could not read %s", path.name)
    return state in ("done", "failed")


def _compress_copy(db_path: Path, output_dir: Path, path: Path) -> Path | None:
    """Compress SVCS's copy and drop the larger one; search follows the new file."""
    from surveillance.server.services.autocompress_runner import compress_file
    from surveillance.storage.db import deep_objects, video_labels

    record = compress_file(path, str(output_dir), "mode0", None, False,
                           output_dir / "frigate", _stop)
    if not record:
        return None
    # Point search at the new file before the old one goes, so it is never lost.
    deep_objects.repoint(db_path, str(path), record["output"])
    video_labels.repoint(db_path, str(path), record["output"])
    path.unlink(missing_ok=True)
    path.with_name(path.name + ".ingested").unlink(missing_ok=True)
    return Path(record["output"])


def _output_dir() -> Path:
    """The dashboard's output folder, set from SVCS_OUTPUT_DIR on first run."""
    from surveillance.server.services.cloud_detection import _default_output_dir
    from surveillance.server.state import _state_lock, _status

    wanted = os.environ.get("SVCS_OUTPUT_DIR", "").strip()
    if wanted:
        with _state_lock:
            _status.setdefault("config", {}).setdefault("output_dir", wanted)
    return Path(_default_output_dir()).resolve()


def build(settings: Settings, output_dir: Path, client=None) -> Bridge:
    client = client or FrigateClient(settings.url, settings.user, settings.password,
                                     settings.verify_tls)
    db_path = output_dir / "metadata.db"
    return Bridge(
        settings, output_dir, client,
        index=lambda path: _searchable(db_path, path, settings.download_models),
        compress=lambda path: _compress_copy(db_path, output_dir, path))


def _loop(bridge: Bridge) -> None:
    last_error = ""
    while not _stop.is_set():
        try:
            bridge.run_once()
            last_error = ""
        except Exception as exc:  # noqa: BLE001 - the watcher must outlive Frigate restarts
            if str(exc) != last_error:      # once, not every poll
                if isinstance(exc, FrigateError):
                    log.warning("%s", exc)
                else:
                    log.exception("Frigate import failed")
                last_error = str(exc)
        _stop.wait(bridge.settings.poll_seconds)


def start_if_configured() -> bool:
    """Start watching Frigate when the environment names one."""
    global _thread
    settings = Settings.from_env()
    if settings is None or (_thread and _thread.is_alive()):
        return False
    from surveillance.server.edition import is_field
    if is_field():
        log.warning("The offline field edition does not connect to Frigate")
        return False
    try:
        bridge = build(settings, _output_dir())
    except (ValueError, OSError) as exc:
        log.error("Frigate is not set up: %s", exc)
        return False
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(bridge,), name="frigate", daemon=True)
    _thread.start()
    log.info("Watching Frigate at %s", settings.url)
    return True


def stop() -> None:
    _stop.set()
