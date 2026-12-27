"""
Did the thing in a motion box actually go anywhere?

Motion detection also boxes things that only seem to move: a parked car on a
camera that shakes, a windscreen catching the light. This compares what is in
a box now with the same spot one and two seconds ago. If the picture still
matches there, allowing a few pixels of wobble, nothing went anywhere.

The answer only hides the box from the recorded boxes. What gets saved in the
video does not depend on it, so a wrong answer cannot lose footage.

Author: Bloodawn (KheivenD), 2026-12-27.
"""

from __future__ import annotations

from collections import deque

import cv2
import numpy as np

_SCALE = 0.5            # pictures are compared at half size
_EVERY_SECONDS = 0.2    # how often a picture is remembered
_LAGS_SECONDS = (1.0, 2.0)
_MATCH = 0.9            # correlation at or above this is the same picture
_CHANGED_LEVEL = 25     # brightness levels
_CHANGED_SHARE = 0.03   # of the pixels, so a small mover in a big box counts
_WOBBLE_PX = 4          # at half size
_MIN_SIDE = 12          # smaller crops cannot be judged
_NEXT_TO = np.ones((3, 3), np.uint8)


class StillCheck:
    """Call observe() on every frame, then is_still() for its boxes."""

    def __init__(self, fps: float) -> None:
        fps = fps if fps and fps > 0 else 25.0
        self._every = max(1, int(round(fps * _EVERY_SECONDS)))
        self._lags = [int(round(fps * s)) for s in _LAGS_SECONDS]
        self._history: deque = deque(maxlen=self._lags[-1] // self._every + 2)
        self._current = None
        self._frame_no = -1

    def reset(self) -> None:
        """Forget the past, e.g. after the camera has moved."""
        self._history.clear()

    def observe(self, frame: np.ndarray) -> None:
        self._frame_no += 1
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        self._current = cv2.resize(gray, None, fx=_SCALE, fy=_SCALE,
                                   interpolation=cv2.INTER_AREA)
        if self._frame_no % self._every == 0:
            self._history.append((self._frame_no, self._current))

    def _past(self, lag: int):
        """The newest remembered picture at least ``lag`` frames old, or None."""
        for number, picture in reversed(self._history):
            if self._frame_no - number >= lag:
                return picture
        return None

    def is_still(self, box, pad: int = 0) -> bool:
        """True when (x, y, w, h) holds the same picture as before.

        ``pad`` is the margin the motion box was grown by; it is trimmed so
        that unchanged surroundings do not outvote a small mover. Without
        enough history, or for a tiny or blank box, the answer is False.
        """
        if self._current is None:
            return False
        x, y, w, h = box
        height, width = self._current.shape[:2]
        x1 = max(0, int((x + pad) * _SCALE))
        y1 = max(0, int((y + pad) * _SCALE))
        x2 = min(width, int((x + w - pad) * _SCALE))
        y2 = min(height, int((y + h - pad) * _SCALE))
        if x2 - x1 < _MIN_SIDE or y2 - y1 < _MIN_SIDE:
            return False
        crop = self._current[y1:y2, x1:x2]
        if float(crop.std()) < 4.0:
            return False
        for lag in self._lags:
            past = self._past(lag)
            if past is None or past.shape != self._current.shape:
                # Two seconds is extra evidence; one second is required.
                if lag == self._lags[0]:
                    return False
                continue
            if not self._matches(crop, past, x1, y1):
                return False
        return True

    @staticmethod
    def _matches(crop, past, x1: int, y1: int) -> bool:
        h, w = crop.shape[:2]
        left, top = max(0, x1 - _WOBBLE_PX), max(0, y1 - _WOBBLE_PX)
        area = past[top:y1 + h + _WOBBLE_PX, left:x1 + w + _WOBBLE_PX]
        scores = cv2.matchTemplate(area, crop, cv2.TM_CCOEFF_NORMED)
        _, best, _, where = cv2.minMaxLoc(scores)
        if best < _MATCH:
            return False
        then = area[where[1]:where[1] + h, where[0]:where[0] + w]
        # A wobble of under a pixel leaves thin bright slivers along every
        # edge. A pixel only counts as changed when nothing next to it in the
        # old picture explains it.
        low = cv2.subtract(cv2.erode(then, _NEXT_TO), _CHANGED_LEVEL)
        high = cv2.add(cv2.dilate(then, _NEXT_TO), _CHANGED_LEVEL)
        changed = np.count_nonzero((crop < low) | (crop > high))
        return changed <= _CHANGED_SHARE * crop.size
