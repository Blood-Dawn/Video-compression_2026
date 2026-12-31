"""
Has this part of the picture changed since the detector last looked at it?

The model is by far the slowest step of a Deep search scan, so it is skipped
for a picture, or a piece of one, that still looks the same.
"""
from __future__ import annotations

import cv2
import numpy as np

THUMB = (320, 180)
STILL_PIXELS = 12   # changed thumbnail pixels below which nothing has moved
RECHECK = 10        # look again after this many skips, moved or not


def thumbnail(frame: np.ndarray) -> np.ndarray:
    return cv2.resize(frame, THUMB, interpolation=cv2.INTER_AREA)


def moved(thumb: np.ndarray, previous: np.ndarray | None) -> bool:
    if previous is None:
        return True
    return np.count_nonzero(cv2.absdiff(thumb, previous) > 25) > STILL_PIXELS


def part(thumb: np.ndarray, area: tuple[int, int, int, int], width: int, height: int) -> np.ndarray:
    """The thumbnail pixels covering ``area`` (x1, y1, x2, y2) of a frame."""
    x1, y1, x2, y2 = area
    across, down = THUMB
    return thumb[y1 * down // height:-(-y2 * down // height),
                 x1 * across // width:-(-x2 * across // width)]
