"""
Numbers about the compression that is running right now.

A small thread reads the run once a second: frames done, the size of the files
written so far (the open segment included), motion regions and, from one pair
of source frames, how detailed and busy the picture is. The history stays after
the run ends, so the Metrics page can be opened at any point.
Author: Bloodawn (KheivenD), 2026-12-31 (live metrics).
"""

import threading
import time
from pathlib import Path

import cv2

from surveillance.engine.analysis.content import measure_frame
from surveillance.server.state import _power_lock, _power_state, _state_lock, _status

# One sample a second; past this the history is thinned, never cut off.
_MAX_POINTS = 900
_PICTURE_EVERY_S = 1.0
_SERIES = ("t", "fps", "output_mb", "kbps", "cpu", "motion", "si", "ti", "luma")


class LiveRun:
    """The history of one run. ``saw_frame`` is called for every source frame."""

    def __init__(self, source: str, encoder=lambda: None):
        path = Path(source) if source else None
        self.source_bytes = path.stat().st_size if path and path.is_file() else 0
        self.encoder = encoder
        self.started = time.time()
        self.history = {name: [] for name in _SERIES}
        self.latest: dict = {}
        self.source_fps = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._every = 1
        self._ticks = 0
        self._paths: set = set()  # every segment file this run has opened
        self._pair: list = []
        self._next_picture = 0.0
        self._picture: dict = {}
        self._last = (self.started, 0, 0, 0, 0)  # time, frames, bytes, regions, open frames
        self._thread = threading.Thread(target=self._loop, daemon=True, name="live-metrics")

    def saw_frame(self, frame) -> None:
        """Keeps two neighbouring frames now and then, as small gray copies."""
        if not self._pair and time.monotonic() < self._next_picture:
            return
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame.copy()
        self._pair.append(gray)
        if len(self._pair) == 2:
            previous, current = self._pair
            found = measure_frame(current, previous)
            self._picture = {k: round(found[k], 1) for k in ("si", "ti", "luma")}
            self._pair = []
            self._next_picture = time.monotonic() + _PICTURE_EVERY_S

    def _output_bytes(self) -> tuple:
        """(bytes written so far, motion regions in the open segment, its frames)."""
        with _state_lock:
            self._paths.update(_status.get("segment_files") or [])
        encoder = self.encoder()
        current = getattr(encoder, "_stream_path", None)
        regions = open_frames = 0
        if current is not None and str(current) not in self._paths:
            self._paths.add(str(current))
        if current is not None and getattr(encoder, "_stream_process", None) is not None:
            regions = getattr(encoder, "_stream_roi_count", 0)
            open_frames = getattr(encoder, "_stream_frame_count", 0)
        # An encrypted segment is replaced by <name>.enc; a discarded one is
        # deleted and so counts for nothing.
        total = sum(_size(name) or _size(f"{name}.enc") for name in self._paths)
        return total, regions, open_frames

    def sample(self, now: "float | None" = None) -> dict:
        now = now or time.time()
        with _state_lock:
            frames = _status.get("frame_count", 0)
            total = _status.get("total_frames", 0)
            segments = _status.get("segment_count", 0)
        with _power_lock:
            cpu = _power_state.get("cpu_pct")
        written, regions, open_frames = self._output_bytes()
        then, frames_then, written_then, regions_then, open_then = self._last
        self._last = (now, frames, written, regions, open_frames)
        span = max(now - then, 1e-6)
        fps = (frames - frames_then) / span
        video_s = frames / self.source_fps if self.source_fps else 0.0
        added = open_frames - open_then
        motion = (regions - regions_then) / added if added > 0 else None
        kbps = None
        if video_s and written:
            # Average over the video so far: the encoder writes in bursts.
            kbps = round(written * 8 / video_s / 1000)
        latest = {
            "elapsed_s": round(now - self.started, 1), "frames": frames, "total_frames": total,
            "segments": segments, "fps": round(fps, 1),
            "realtime": round(fps / self.source_fps, 2) if self.source_fps else None,
            "eta_s": round((total - frames) / fps) if total > frames and fps > 0 else None,
            "output_bytes": written, "kbps": kbps, "cpu": cpu,
            "motion": round(motion, 1) if motion is not None else None,
            "smaller_by": self._smaller_by(written, frames, total),
            **self._picture,
        }
        row = {"t": latest["elapsed_s"], "output_mb": round(written / 1e6, 2), **latest}
        with self._lock:
            self.latest = latest
            self._record(row)
        return latest

    def _smaller_by(self, written: int, frames: int, total: int) -> "float | None":
        """How the output compares with the part of the source read so far."""
        if not (self.source_bytes and total and written > 65536):
            return None
        return round(self.source_bytes * min(frames / total, 1.0) / written, 2)

    def _record(self, row: dict) -> None:
        self._ticks += 1
        if self._ticks % self._every:
            return
        for name in _SERIES:
            self.history[name].append(row.get(name))
        if len(self.history["t"]) >= _MAX_POINTS:
            for name in _SERIES:
                del self.history[name][::2]
            self._every *= 2

    def snapshot(self) -> dict:
        with self._lock:
            return {"now": dict(self.latest),
                    "history": {k: list(v) for k, v in self.history.items()}}

    def _loop(self) -> None:
        while not self._stop.wait(1.0):
            self.sample()

    def start(self) -> "LiveRun":
        self._thread.start()
        return self

    def finish(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=3)
        self.sample()


def _size(path) -> int:
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0


_current: "LiveRun | None" = None


def begin(source: str, encoder) -> LiveRun:
    global _current
    _current = LiveRun(source, encoder).start()
    return _current


def report() -> dict:
    with _state_lock:
        running = bool(_status.get("running"))
    if _current is None:
        return {"running": running, "now": {}, "history": {}}
    return {"running": running, "source_fps": _current.source_fps, **_current.snapshot()}
