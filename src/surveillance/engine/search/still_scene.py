"""
What did not move in a clip, as one picture: ``<clip name>.still.jpg``.

Modes 1 and 3 save only the moving parts well (mode 3 blacks out the rest), so a
parked truck is faint or missing in the saved video. While a segment is written
the pipeline keeps a few of its original frames; their middle value at every
pixel leaves what stayed put and drops what passed by. Deep search and Search by
picture look at this picture too.
"""
from __future__ import annotations

import logging
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger(__name__)

SUFFIX = ".still.jpg"
_FRAMES = 9             # at most this many are held, spread over the segment
_WIDTH = 1920
_QUALITY = 88


def sidecar_path(clip: str | Path) -> Path:
    clip = Path(clip)
    return clip.with_name(clip.name + SUFFIX)


class StillScene:
    """Collects frames of one segment without its memory growing with length."""

    def __init__(self):
        self._kept: list[np.ndarray] = []
        self._stride = 1
        self._seen = 0

    def add(self, frame: np.ndarray) -> None:
        if self._seen % self._stride == 0:
            height, width = frame.shape[:2]
            if width > _WIDTH:
                frame = cv2.resize(frame, (_WIDTH, height * _WIDTH // width),
                                   interpolation=cv2.INTER_AREA)
            else:
                frame = frame.copy()
            self._kept.append(frame)
            if len(self._kept) > _FRAMES:
                del self._kept[1::2]
                self._stride *= 2
        self._seen += 1

    def picture(self) -> np.ndarray | None:
        """The unchanging scene, or None when too few frames to tell."""
        if len(self._kept) < 3:
            return None
        middle = len(self._kept) // 2
        return np.partition(np.stack(self._kept), middle, axis=0)[middle]


def save(clip: str | Path, picture: np.ndarray) -> None:
    """A failure here never stops a recording."""
    if not Path(clip).is_file():
        return
    try:
        ok, data = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, _QUALITY])
        if ok:
            sidecar_path(clip).write_bytes(data.tobytes())
    except (OSError, cv2.error) as exc:
        log.warning("Could not save the still picture of %s: %s", Path(clip).name, exc)


def load(clip: str | Path) -> np.ndarray | None:
    # imread cannot open non-English file names on Windows.
    try:
        data = np.frombuffer(sidecar_path(clip).read_bytes(), dtype=np.uint8)
    except OSError:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
