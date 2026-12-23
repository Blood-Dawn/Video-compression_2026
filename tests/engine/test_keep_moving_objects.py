"""Modes 2 and 3 blank everything outside the detected boxes, so a moving car
that gets no box disappears from the recording."""
from types import SimpleNamespace as R

import numpy as np
import pytest

from surveillance.engine.detection.object_filter import ObjectFilter
from surveillance.engine.pipeline.pipeline import _min_motion_area


@pytest.mark.parametrize("width,height,expected", [
    (320, 240, 100), (720, 480, 103), (1280, 720, 276), (1920, 1080, 500), (3840, 2160, 500),
])
def test_small_objects_count_in_modes_that_blank_the_rest(width, height, expected):
    assert _min_motion_area("mode2", width, height) == expected
    assert _min_motion_area("mode3", width, height) == expected


def test_other_modes_keep_the_old_minimum():
    assert _min_motion_area("mode0", 720, 480) == 500
    assert _min_motion_area("mode1", 720, 480) == 500


class _Detector:
    """Finds a car at a fixed place in the frame, but only with room around it."""

    def __init__(self, car_xyxy):
        self.car = car_xyxy
        self.seen = []
        self.crop_origin = (0, 0)

    def infer(self, crop):
        self.seen.append(crop.shape[:2])
        ox, oy = int(crop[0, 0, 0]), int(crop[0, 0, 1])   # the frame encodes position
        x1, y1, x2, y2 = self.car
        if crop.shape[0] < 96:
            return []
        return [R(class_name="car", score=0.9, xyxy=(x1 - ox, y1 - oy, x2 - ox, y2 - oy))]


def _positions(side=200):
    frame = np.zeros((side, side, 3), np.uint8)
    frame[:, :, 0] = np.arange(side)[None, :]
    frame[:, :, 1] = np.arange(side)[:, None]
    return frame


def _filter(detector):
    f = ObjectFilter(context_pad=1.0, use_suppression=False)
    f._onnx, f._backend, f._available = detector, "onnx", True
    return f


def test_a_small_box_is_judged_with_its_surroundings():
    detector = _Detector((100, 100, 124, 120))
    kept = _filter(detector).filter(_positions(), [R(x=100, y=100, w=24, h=20)])
    assert len(kept) == 1
    assert detector.seen == [(96, 96)]


def test_a_neighbour_in_the_surroundings_does_not_count():
    detector = _Detector((150, 150, 170, 170))          # inside the crop, outside the box
    assert _filter(detector).filter(_positions(), [R(x=100, y=100, w=24, h=20)]) == []


class _BrokenDetector:
    """ONNX backend whose inference fails: infer() returns [] and sets the flag."""

    last_infer_failed = False

    def infer(self, crop):
        self.last_infer_failed = True
        return []


def test_a_failing_detector_keeps_the_box_when_looking_around_it():
    f = _filter(_BrokenDetector())
    kept = f.filter(_positions(), [R(x=100, y=100, w=24, h=20)])
    assert len(kept) == 1 and f.detector_failing
