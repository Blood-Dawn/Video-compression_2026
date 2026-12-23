"""
Name the colours of a detected car or person.

A car is judged on the middle of its box, a person on two bands (top and
legs), so "red shirt" and "black pants" can be asked for separately. Each
answer is the share of those pixels per colour name, which lets a search ask
for "mostly red" instead of trusting one winning label.
"""
from __future__ import annotations

import cv2
import numpy as np

NAMES = ("black", "white", "gray", "red", "orange", "yellow", "green", "blue",
         "purple", "brown")
# (left, top, right, bottom) as fractions of the box.
_BODY = (0.2, 0.35, 0.8, 0.75)     # below the windows, which read as black
_TOP = (0.25, 0.18, 0.75, 0.48)
_LEGS = (0.3, 0.55, 0.7, 0.88)
# OpenCV hue runs 0..179. Upper edge of each hue band, then its name.
_HUES = ((8, "red"), (20, "orange"), (34, "yellow"), (85, "green"), (132, "blue"),
         (155, "purple"), (180, "red"))


def pixel_shares(pixels: np.ndarray) -> dict[str, float]:
    """{name: share} over a BGR picture."""
    hsv = cv2.cvtColor(pixels, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(np.int16)
    hue, sat, val = hsv[:, 0], hsv[:, 1], hsv[:, 2]
    black = (val < 55) | ((val < 75) & (sat < 60))
    # Weakly coloured pixels read as white, gray or black to a person. Shade
    # outdoors is bluish, so blue needs to be stronger than other colours.
    plain = ~black & ((sat < 50) | ((hue >= 85) & (hue < 132) & (sat < 80)))
    white = plain & (val >= 160)
    counts = {"black": black, "white": white, "gray": plain & ~white}
    coloured = ~black & ~plain
    low = 0
    for high, name in _HUES:
        band = coloured & (hue >= low) & (hue < high)
        counts[name] = counts.get(name, False) | band
        low = high
    # Dark orange and dull yellow are what people call brown.
    brown = (counts["orange"] | counts["yellow"]) & (val < 150)
    counts["orange"] &= ~brown
    counts["yellow"] &= ~brown
    counts["brown"] = brown
    total = max(len(hue), 1)
    return {name: float(np.count_nonzero(mask)) / total for name, mask in counts.items()}


def _band(crop: np.ndarray, where: tuple) -> np.ndarray:
    height, width = crop.shape[:2]
    left, top, right, bottom = where
    part = crop[int(height * top):max(int(height * bottom), int(height * top) + 1),
                int(width * left):max(int(width * right), int(width * left) + 1)]
    return part if part.size else crop


def regions(name: str, crop: np.ndarray) -> dict[str, dict[str, float]]:
    """{"body": shares} for a vehicle or animal, {"top":, "legs":} for a person."""
    if name == "person":
        return {"top": pixel_shares(_band(crop, _TOP)), "legs": pixel_shares(_band(crop, _LEGS))}
    return {"body": pixel_shares(_band(crop, _BODY))}


def average(views: list[dict]) -> dict[str, dict[str, float]]:
    """Mean shares over several views of one object, small shares dropped."""
    out: dict[str, dict[str, float]] = {}
    for part in views[0] if views else ():
        means = {n: sum(v[part].get(n, 0.0) for v in views) / len(views) for n in NAMES}
        out[part] = {n: round(s, 3) for n, s in means.items() if s >= 0.1}
    return out
