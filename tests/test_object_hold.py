"""Stopped and briefly missed objects stay in the picture (modes 2 and 3)."""

import numpy as np

from surveillance.engine.detection.object_hold import ObjectHolder

FRAME = np.zeros((240, 640, 3), np.uint8)


class _Scene:
    """A detector that sees one car wherever ``box`` currently is."""

    def __init__(self):
        self.box = None

    def locate(self, frame, area):
        if self.box is None:
            return []
        cx = (self.box[0] + self.box[2]) / 2
        cy = (self.box[1] + self.box[3]) / 2
        if area[0] <= cx <= area[2] and area[1] <= cy <= area[3]:
            return [("car", self.box)]
        return []


def _drive_then_stop(holder, scene, stopped_frames):
    for i in range(60):
        scene.box = (40 + 4 * i, 100, 120 + 4 * i, 140)
        x1, y1, x2, y2 = scene.box
        holder.step(FRAME, [(x1 - 5, y1 - 5, x2 - x1 + 10, y2 - y1 + 10)])
    out = []
    for _ in range(stopped_frames):
        out = holder.step(FRAME, [])  # no motion: the car is standing still
    return out


def _covers(held, box):
    return any(x <= box[0] and y <= box[1] and x + w >= box[2] and y + h >= box[3]
               for x, y, w, h, _ in held)


def test_a_car_that_stops_keeps_its_box():
    scene = _Scene()
    holder = ObjectHolder(scene.locate, fps=30)
    held = _drive_then_stop(holder, scene, 900)
    assert _covers(held, scene.box)
    assert held[0][4] == "car"


def test_the_box_goes_soon_after_the_car_does():
    scene = _Scene()
    holder = ObjectHolder(scene.locate, fps=30)
    _drive_then_stop(holder, scene, 60)
    scene.box = None
    held = None
    for _ in range(40):
        held = holder.step(FRAME, [])
    assert held == []


def test_a_short_detector_miss_does_not_blink():
    scene = _Scene()
    holder = ObjectHolder(scene.locate, fps=30)
    _drive_then_stop(holder, scene, 1)
    where, scene.box = scene.box, None
    assert all(_covers(holder.step(FRAME, []), where) for _ in range(20))


def test_something_that_never_travels_is_not_held_for_ever():
    # A parked car shaken into "motion" for a moment.
    scene = _Scene()
    scene.box = (300, 100, 380, 140)
    holder = ObjectHolder(scene.locate, fps=30)
    holder.step(FRAME, [(295, 95, 90, 50)])
    held = None
    for _ in range(400):
        held = holder.step(FRAME, [])
    # Still found every time it is looked at, but it has not moved.
    assert held == []


def test_reset_forgets_everything():
    scene = _Scene()
    holder = ObjectHolder(scene.locate, fps=30)
    _drive_then_stop(holder, scene, 1)
    holder.reset()
    scene.box = None
    assert holder.step(FRAME, []) == []


def test_a_box_that_only_grows_has_not_travelled():
    # A half-hidden parked car: the detector's box jumps wider on one side.
    scene = _Scene()
    scene.box = (300, 100, 380, 140)
    holder = ObjectHolder(scene.locate, fps=30)
    holder.step(FRAME, [(295, 95, 90, 50)])
    held = None
    for i in range(400):
        scene.box = (300, 100, 380 + min(i, 60), 140)
        held = holder.step(FRAME, [])
    assert held == []
