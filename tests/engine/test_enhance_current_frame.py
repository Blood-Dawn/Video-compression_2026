"""AI sharpening must only ever write pixels taken from the frame being saved.

It used to run in a background thread and paste the finished patch onto a
later frame, so moving objects in the recording showed an older picture of
themselves (5 to 24 frames old on real footage).
"""
from types import SimpleNamespace as R

import numpy as np

from surveillance.engine.pipeline.pipeline import _RoiSharpener


class _AddOne:
    """Stands in for a model: the output is the input region, plus one."""

    def __init__(self):
        self.calls = 0

    def upscale_roi(self, frame, bbox):
        self.calls += 1
        x, y, w, h = bbox
        out = frame.copy()
        out[y:y + h, x:x + w] += 1
        return out


def _frame(value):
    return np.full((100, 100, 3), value, np.uint8)


BOX = [R(x=10, y=10, w=20, h=20)]


def test_each_sharpened_frame_uses_its_own_pixels():
    sharpener = _RoiSharpener(_AddOne(), every_n=1, max_roi_px=200)
    for value in (10, 50, 90):
        frame = _frame(value)
        out = sharpener.step(frame, BOX)
        assert (out[10:30, 10:30] == value + 1).all()
        assert (out[50:, 50:] == value).all()
        assert (frame == value).all()          # the caller's frame is left alone


def test_frames_between_sharpened_ones_stay_as_recorded():
    model = _AddOne()
    sharpener = _RoiSharpener(model, every_n=3, max_roi_px=200)
    values = [int(sharpener.step(_frame(10 * i), BOX)[15, 15, 0]) for i in range(1, 7)]
    assert values == [11, 20, 30, 41, 50, 60]
    assert model.calls == 2


def test_regions_too_small_or_too_big_are_not_sent_to_the_model():
    model = _AddOne()
    sharpener = _RoiSharpener(model, every_n=1, max_roi_px=50)
    frame = _frame(10)
    out = sharpener.step(frame, [R(x=0, y=0, w=8, h=8), R(x=0, y=0, w=80, h=80)])
    assert out is frame and model.calls == 0


def test_a_failing_model_keeps_the_recorded_pixels():
    class _Broken:
        def upscale_roi(self, frame, bbox):
            raise RuntimeError("no memory")

    frame = _frame(10)
    assert _RoiSharpener(_Broken(), every_n=1, max_roi_px=200).step(frame, BOX) is frame
