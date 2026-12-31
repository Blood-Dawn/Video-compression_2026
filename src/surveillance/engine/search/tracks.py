"""
Join the boxes of one car or person across frames into one appearance.

A search result should be "this truck, 0:12 to 0:19", not forty boxes. Boxes
are matched to where the object should be by now (its last position plus its
speed), so fast traffic sampled twice a second still holds together.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment

VEHICLES = ("car", "truck", "bus")
_MAX_GAP = 3.0          # seconds an object may go unseen and stay the same one
_PARKED_IOU = 0.7       # a still object that comes back in the same place is the same one
_VIEWS = 3              # pictures kept per object, biggest and surest first
_SURE = 0.6             # only a box this sure may start a new appearance
_FIT = 0.1              # weakest match in position that still counts
_LOOK = 4.0             # how much matching colors count against matching position


@dataclass
class View:
    seconds: float
    quality: float
    box: tuple[float, float, float, float]  # fractions of the frame
    image: np.ndarray


@dataclass
class Track:
    box: tuple[int, int, int, int]
    first: float
    last: float
    start_box: tuple[int, int, int, int]
    speed: tuple[float, float] = (0.0, 0.0)
    hits: int = 0
    best_score: float = 0.0
    names: dict[str, float] = field(default_factory=dict)
    views: list[View] = field(default_factory=list)
    path: list[tuple] = field(default_factory=list)   # (seconds, x, y, w, h), fractions
    look: np.ndarray | None = None

    @property
    def name(self) -> str:
        return max(self.names, key=self.names.get)

    @property
    def moved(self) -> bool:
        """Whether it travelled more than its own size."""
        x1, y1, x2, y2 = self.start_box
        size = max(x2 - x1, y2 - y1)
        return bool(_distance(self.box, self.start_box) > size)


def _group(name: str) -> str:
    # The detector flips between car, truck and bus on one vehicle.
    return "vehicle" if name in VEHICLES else name


def _centre(box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _distance(a, b) -> float:
    (ax, ay), (bx, by) = _centre(a), _centre(b)
    return float(np.hypot(ax - bx, ay - by))


def iou(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def _colors(frame: np.ndarray, box) -> np.ndarray:
    """Color make-up of the middle of a box, where there is least background."""
    x1, y1, x2, y2 = box
    dx, dy = (x2 - x1) // 5, (y2 - y1) // 10
    crop = frame[y1 + dy:max(y2 - dy, y1 + dy + 1), x1 + dx:max(x2 - dx, x1 + dx + 1)]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1, 2], None, [12, 4, 4], [0, 180, 0, 256, 0, 256]).ravel()
    return hist / max(hist.sum(), 1)


def _alike(a: np.ndarray, b: np.ndarray) -> float:
    """1 for the same colors, 0 for none in common."""
    return float(np.sqrt(a * b).sum())


def _fit(track: Track, found, seconds: float) -> float:
    """How well a new box continues a track; 0 means it does not."""
    if _group(found.name) != _group(track.name):
        return 0.0
    gap = seconds - track.last
    if gap > _MAX_GAP:
        still = not track.moved and iou(track.box, found.box) >= _PARKED_IOU
        return iou(track.box, found.box) if still else 0.0
    dx, dy = track.speed[0] * gap, track.speed[1] * gap
    expected = (track.box[0] + dx, track.box[1] + dy, track.box[2] + dx, track.box[3] + dy)
    size = max(track.box[2] - track.box[0], track.box[3] - track.box[1])
    wide = max(found.box[2] - found.box[0], found.box[3] - found.box[1])
    if not 0.5 <= wide / max(size, 1) <= 2.0:
        return 0.0
    # A new track has no speed yet, so allow it to have jumped further.
    reach = size * (1.0 if track.hits > 1 else 2.0)
    near = 1.0 - _distance(expected, found.box) / max(reach, 1)
    return max(iou(expected, found.box) + max(near, 0.0), 0.0)


def _add(track: Track, found, seconds: float, frame: np.ndarray) -> None:
    gap = seconds - track.last
    if track.hits and gap > 0:
        (ax, ay), (bx, by) = _centre(track.box), _centre(found.box)
        track.speed = ((bx - ax) / gap, (by - ay) / gap)
    look = _colors(frame, found.box)
    track.look = look if track.look is None else 0.5 * track.look + 0.5 * look
    track.box, track.last = found.box, seconds
    track.hits += 1
    track.best_score = max(track.best_score, found.score)
    track.names[found.name] = track.names.get(found.name, 0.0) + found.score
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = found.box
    track.path.append((round(seconds, 2), round(x1 / width, 4), round(y1 / height, 4),
                       round((x2 - x1) / width, 4), round((y2 - y1) / height, 4)))
    _keep_view(track, found, seconds, frame)


def _keep_view(track: Track, found, seconds: float, frame: np.ndarray) -> None:
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = found.box
    quality = (x2 - x1) * (y2 - y1) * found.score
    if x1 <= 1 or y1 <= 1 or x2 >= width - 1 or y2 >= height - 1:
        quality *= 0.5      # cut off by the edge of the picture
    if len(track.views) == _VIEWS and quality <= track.views[-1].quality:
        return
    where = (x1 / width, y1 / height, (x2 - x1) / width, (y2 - y1) / height)
    track.views.append(View(seconds, quality, where, frame[y1:y2, x1:x2].copy()))
    track.views.sort(key=lambda v: v.quality, reverse=True)
    del track.views[_VIEWS:]


class Tracker:
    def __init__(self):
        self.tracks: list[Track] = []
        self._open: list[Track] = []

    def update(self, seconds: float, found: list, frame: np.ndarray) -> None:
        looks = [_colors(frame, f.box) for f in found]
        sure = [j for j, f in enumerate(found) if f.score >= _SURE]
        weak = [j for j, f in enumerate(found) if f.score < _SURE]
        matched = self._pair(list(range(len(self._open))), sure, found, looks, seconds)
        # A half hidden object scores low for a moment. Let it carry on an
        # appearance that nothing surer claimed, but never start one.
        left = [i for i in range(len(self._open)) if i not in matched]
        matched |= self._pair(left, weak, found, looks, seconds)
        for i, j in matched.items():
            _add(self._open[i], found[j], seconds, frame)
        taken = set(matched.values())
        for j in sure:
            if j not in taken:
                box = found[j]
                track = Track(box.box, seconds, seconds, box.box)
                _add(track, box, seconds, frame)
                self._open.append(track)
                self.tracks.append(track)
        # Moving things that are long gone cannot come back; parked ones can.
        self._open = [t for t in self._open if seconds - t.last <= _MAX_GAP or not t.moved]

    def _pair(self, tracks: list[int], boxes: list[int], found: list, looks: list,
              seconds: float) -> dict[int, int]:
        """Match open appearances to boxes so the total fit is highest."""
        if not tracks or not boxes:
            return {}
        score = np.zeros((len(tracks), len(boxes)))
        for a, i in enumerate(tracks):
            track = self._open[i]
            for b, j in enumerate(boxes):
                fit = _fit(track, found[j], seconds)
                if fit > _FIT:
                    score[a, b] = max(fit + _LOOK * (_alike(track.look, looks[j]) - 0.5), 1e-6)
        rows, cols = linear_sum_assignment(score, maximize=True)
        return {tracks[a]: boxes[b] for a, b in zip(rows, cols) if score[a, b] > 0}

    def results(self) -> list[Track]:
        """Appearances worth showing: seen twice, or once and very clearly."""
        return [t for t in self.tracks if t.hits >= 2 or t.best_score >= 0.7]
