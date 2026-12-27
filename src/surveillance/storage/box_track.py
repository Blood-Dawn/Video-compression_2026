"""
surveillance.storage.box_track  -  Boxes kept beside a clip instead of in its picture.

With "Burn boxes" off the saved video stays clean, so search later sees the real
pixels. What the detector found is written to ``<clip name>.boxes.gz`` next to
the clip, and the player draws it over the video when asked.

File format (gzip text): a JSON header line, then one JSON line
``[frame_index, [[x, y, w, h, label], ...]]`` each time the boxes change. Lines
are written as frames arrive, so memory does not grow with the clip length.
"""

from __future__ import annotations

import gzip
import json
import logging
import threading
from pathlib import Path

from surveillance.engine.search import still_scene

log = logging.getLogger(__name__)

SUFFIX = ".boxes.gz"


def sidecar_path(clip: str | Path) -> Path:
    clip = Path(clip)
    return clip.with_name(clip.name + SUFFIX)


def remove(clip: str | Path) -> None:
    """Delete what is kept beside a clip that is being erased or locked: its
    boxes and its still picture. Never raises."""
    try:
        sidecar_path(clip).unlink(missing_ok=True)
        still_scene.sidecar_path(clip).unlink(missing_ok=True)
    except OSError as exc:
        log.warning("Could not delete the boxes of %s: %s", Path(clip).name, exc)


class BoxTrackWriter:
    """Writes one clip's boxes. A failure here never stops a recording.

    No file is created until a frame has a box, so quiet clips leave nothing.
    """

    def __init__(self, clip: str | Path, width: int, height: int, fps: float):
        self.path = sidecar_path(clip)
        self._header = {"v": 1, "width": int(width), "height": int(height),
                        "fps": float(fps)}
        self._file = None
        self._last: list = []
        self._failed = False
        # The stop button discards from another thread while frames are added.
        self._lock = threading.RLock()

    def add(self, frame_index: int, boxes, labels=None) -> None:
        with self._lock:
            self._add(frame_index, boxes, labels)

    def _add(self, frame_index: int, boxes, labels) -> None:
        if self._failed:
            return
        labels = labels or []
        row = [[int(x), int(y), int(w), int(h), str(labels[i]) if i < len(labels) else ""]
               for i, (x, y, w, h) in enumerate(boxes)]
        if row == self._last:
            return
        try:
            if self._file is None:
                self._file = gzip.open(self.path, "wt", encoding="utf-8", compresslevel=5)
                self._file.write(json.dumps(self._header) + "\n")
            self._file.write(json.dumps([frame_index, row], separators=(",", ":")) + "\n")
            self._last = row
        except OSError as exc:
            log.warning("Could not save boxes for %s: %s", self.path.name, exc)
            self.discard()

    def close(self) -> None:
        with self._lock:
            self._close()

    def _close(self) -> None:
        if self._file is None:
            return
        try:
            self._file.close()
            self._file = None
        except OSError as exc:
            log.warning("Could not save boxes for %s: %s", self.path.name, exc)
            self.discard()

    def discard(self) -> None:
        """Drop the file: the clip was aborted or could not be written."""
        with self._lock:
            self._discard()

    def _discard(self) -> None:
        self._failed = True
        opened, self._file = self._file, None
        if opened is None:
            return
        try:
            opened.close()
        except OSError:
            pass
        remove(self.path.with_name(self.path.name[:-len(SUFFIX)]))
