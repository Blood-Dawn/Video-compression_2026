"""
object_hold.py

Keep a person or vehicle in the picture while it is still there.

Modes 2 and 3 show only what is inside the boxes, and the boxes come from
motion. A car that stops at a light is soon part of MOG2's background, so it
had no box and vanished until it drove off again. The detector can also miss
a moving car for a few frames, which showed as blinking.

ObjectHolder remembers each detected object and its box. Every few frames it
asks the detector whether the object is still there, and returns a box for:

* anything confirmed within the last ``coast`` frames (covers short misses)
* anything that has really travelled, for as long as the detector finds it

An object that never travels (a parked car shaken into "motion" by the
camera) is only held for the short coast. A held box shows live pixels, so a
box held slightly too long can not put wrong content in the picture.

Author: Bloodawn (KheivenD)
"""

from __future__ import annotations

import numpy as np

_CHECK_EVERY = 5        # frames between looks at a moving object
_STILL_EVERY = 15       # frames between looks at an object that is not moving
_SCAN_EVERY = 5         # frames between searches of motion for new objects
_STILL_PX = 4           # a smaller move than this counts as not moving
_COAST_SECONDS = 1.0    # how long a box outlives the last sighting
_TRAVEL_FRACTION = 0.4  # of the object's longer side, to count as travelled
_TRAVEL_MIN_PX = 16
_IDLE_SECONDS = 10.0    # without motion, then a never-travelled object is dropped
_SAME_IOU = 0.3
_PAD = 8
_EXPLAINED = 0.7        # of a motion region filled by held boxes


def _iou(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union


def _explained(area, boxes, pad: int = _PAD) -> bool:
    """True when ``boxes`` already fill most of ``area``."""
    x1, y1, x2, y2 = area
    filled = np.zeros((max(1, y2 - y1), max(1, x2 - x1)), np.uint8)
    for bx1, by1, bx2, by2 in boxes:
        filled[max(0, by1 - pad - y1):max(0, by2 + pad - y1),
               max(0, bx1 - pad - x1):max(0, bx2 + pad - x1)] = 1
    return float(filled.mean()) >= _EXPLAINED


def covered(box, others) -> bool:
    """True when the (x, y, w, h) boxes in ``others`` fill most of ``box``."""
    x, y, w, h = box
    return _explained((x, y, x + w, y + h),
                      [(ox, oy, ox + ow, oy + oh) for ox, oy, ow, oh in others],
                      pad=0)


def _shift(a, b) -> float:
    """How far box ``a`` has moved to become ``b``.

    Both sides of an axis must move the same way. A detector box that grows or
    shrinks on one side (a half-hidden parked car) has not moved.
    """
    total = 0.0
    for low, high in ((0, 2), (1, 3)):
        d1, d2 = b[low] - a[low], b[high] - a[high]
        if d1 * d2 > 0:
            total += min(abs(d1), abs(d2))
    return total


class _Held:
    def __init__(self, label: str, box, frame_no: int) -> None:
        self.label = label
        self.box = box
        self.start = box
        self.last_seen = frame_no
        self.last_check = frame_no
        self.last_motion = frame_no
        self.still = False
        self.travelled = False

    def saw(self, label: str, box, frame_no: int) -> None:
        self.still = max(abs(a - b) for a, b in zip(box, self.box)) < _STILL_PX
        self.label, self.box, self.last_seen = label, box, frame_no
        need = max(_TRAVEL_MIN_PX,
                   _TRAVEL_FRACTION * max(box[2] - box[0], box[3] - box[1]))
        if _shift(self.start, box) >= need:
            self.travelled = True


class ObjectHolder:
    """``locate(frame, (x1, y1, x2, y2))`` returns [(label, box)] near a box."""

    def __init__(self, locate, fps: float) -> None:
        self._locate = locate
        self._coast = max(_STILL_EVERY * 2, int(round((fps or 25) * _COAST_SECONDS)))
        self._idle = int(round((fps or 25) * _IDLE_SECONDS))
        self._objects: list[_Held] = []
        self._frame_no = 0
        self.travelled_boxes: set = set()  # of the last step's boxes

    def reset(self) -> None:
        """Forget everything, e.g. after the camera has moved."""
        self._objects = []
        self.travelled_boxes = set()

    def step(self, frame, motion_boxes) -> list:
        """Advance one frame. ``motion_boxes`` are (x, y, w, h) regions that
        already passed the detector gate. Returns [(x, y, w, h, label)]."""
        self._frame_no += 1
        now = self._frame_no
        fh, fw = frame.shape[:2]

        if (now - 1) % _SCAN_EVERY == 0:
            self._scan_motion(frame, motion_boxes, now)
        self._recheck(frame, now)

        self._objects = [
            o for o in self._objects
            if now - o.last_seen <= self._coast
            and (o.travelled or now - o.last_motion <= self._idle)]
        return self._boxes_to_hold(now, fw, fh)

    def _scan_motion(self, frame, motion_boxes, now: int) -> None:
        """Motion that no held object explains may be a new one."""
        for x, y, w, h in motion_boxes:
            area = (x, y, x + w, y + h)
            # A region that held boxes already fill holds nothing new;
            # skipping it saves a detector run per object per look.
            if _explained(area, [o.box for o in self._objects]):
                for obj in self._objects:
                    if _iou(area, obj.box) >= _SAME_IOU:
                        obj.last_motion = now
            else:
                for label, box in self._locate(frame, area):
                    self._sight(label, box, now)

    def _recheck(self, frame, now: int) -> None:
        """Look again for objects that motion did not bring up just now."""
        for obj in self._objects:
            if now - obj.last_check < (_STILL_EVERY if obj.still else _CHECK_EVERY):
                continue
            obj.last_check = now
            found = [(label, box) for label, box in self._locate(frame, obj.box)
                     if _iou(box, obj.box) >= _SAME_IOU]
            if found:
                label, box = max(found, key=lambda f: _iou(f[1], obj.box))
                obj.saw(label, box, now)

    def _boxes_to_hold(self, now: int, fw: int, fh: int) -> list:
        held = []
        self.travelled_boxes = set()
        for obj in self._objects:
            if not obj.travelled and now - obj.last_motion > self._coast:
                continue  # seen, but nothing says it ever moved
            x1 = max(0, obj.box[0] - _PAD)
            y1 = max(0, obj.box[1] - _PAD)
            x2 = min(fw, obj.box[2] + _PAD)
            y2 = min(fh, obj.box[3] + _PAD)
            if x2 > x1 and y2 > y1:
                held.append((x1, y1, x2 - x1, y2 - y1, obj.label))
                if obj.travelled:
                    self.travelled_boxes.add((x1, y1, x2 - x1, y2 - y1))
        return held

    def _sight(self, label: str, box, now: int) -> None:
        best = max(self._objects, key=lambda o: _iou(o.box, box), default=None)
        if best is not None and _iou(best.box, box) >= _SAME_IOU:
            best.saw(label, box, now)
            best.last_check = best.last_motion = now
        else:
            self._objects.append(_Held(label, box, now))
