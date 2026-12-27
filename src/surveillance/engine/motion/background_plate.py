"""
background_plate.py

The picture of the empty scene that mode 2 pastes moving objects onto.

It used to be a running average of the pixels outside the motion mask. That
left see-through "ghost" cars: the average blends whatever stood there, and
road uncovered by a car that was there at the start still counts as motion
for a while, so the blend was slow to clear.

The plate is now the per-pixel median of a few frames spread over several
seconds. Something that was there for less than half of them is simply gone,
with no blend. It does not use the motion mask at all.

Author: Bloodawn (KheivenD)
"""

from __future__ import annotations

from collections import deque

import cv2
import numpy as np

_SAMPLES = 9
_FILL_SECONDS = 0.45    # between samples until the window is full (warmup)
_SPACING_SECONDS = 1.5  # between samples after that

# Sorting network that leaves the median of nine values in position 4.
_MEDIAN9 = ((1, 2), (4, 5), (7, 8), (0, 1), (3, 4), (6, 7), (1, 2), (4, 5),
            (7, 8), (0, 3), (5, 8), (4, 7), (3, 6), (1, 4), (2, 5), (4, 7),
            (4, 2), (6, 4), (4, 2))


def median_of(frames) -> np.ndarray:
    """Per-pixel median of 1 to 9 frames (cycled up to nine)."""
    values = [frames[i % len(frames)] for i in range(_SAMPLES)]
    for low, high in _MEDIAN9:
        values[low], values[high] = (cv2.min(values[low], values[high]),
                                     cv2.max(values[low], values[high]))
    return values[4]


class BackgroundPlate:
    """Feed frames to ``learn``; ``image()`` is the empty scene."""

    def __init__(self, fps: float, every_nth: int = 1) -> None:
        """``every_nth``: ``learn`` is called on every Nth source frame."""
        per_second = (fps or 25) / max(1, every_nth)
        self._fill = max(1, int(round(per_second * _FILL_SECONDS)))
        self._spacing = max(1, int(round(per_second * _SPACING_SECONDS)))
        self._samples: deque = deque(maxlen=_SAMPLES)
        self._since = 0
        self._image = None

    def clear(self) -> None:
        self._samples.clear()
        self._since = 0
        self._image = None

    def restart(self, frame) -> None:
        """Start again from one picture of the scene."""
        self.clear()
        self._samples.append(frame.copy())
        self._image = None

    def learn(self, frame, exclude=()) -> None:
        """Take a sample if one is due.

        ``exclude`` is (x, y, w, h) boxes of objects known to be there: the
        last sample's pixels are kept under them, so a car waiting at a light
        does not become part of the scene.
        """
        if self._samples and self._samples[-1].shape != frame.shape:
            self.clear()
        if self._samples:
            self._since += 1
            full = len(self._samples) == _SAMPLES
            if self._since < (self._spacing if full else self._fill):
                return
        sample = frame.copy()
        if self._samples:
            last = self._samples[-1]
            for x, y, w, h in exclude:
                sample[y:y + h, x:x + w] = last[y:y + h, x:x + w]
        self._samples.append(sample)
        self._since = 0
        self._image = None

    def image(self):
        """The plate as a frame, or None before anything was learned."""
        if self._image is None and self._samples:
            self._image = median_of(list(self._samples))
        return self._image
