"""Captions and signs are not plates, and dark plates are also read inverted."""
from types import SimpleNamespace

import numpy as np

from surveillance.engine.enhancement import plate_reader
from surveillance.engine.enhancement.plate_filters import FixedTextFilter, is_light_on_dark

_FRAME = np.zeros((200, 400, 3), dtype=np.uint8)


def _plate(background: int, text: int) -> np.ndarray:
    crop = np.full((20, 60, 3), background, dtype=np.uint8)
    crop[5:15, 10:50:6] = text
    return crop


def test_polarity_comes_from_the_two_tones_not_the_brightness():
    assert is_light_on_dark(_plate(10, 240))
    assert not is_light_on_dark(_plate(240, 10))
    assert not is_light_on_dark(_plate(70, 10))     # a dim black-on-white plate


def _watch(vehicles, boxes):
    """Show one box per frame and say which frames' boxes are called text."""
    fixed = FixedTextFilter(lambda frame: vehicles)
    spots = [fixed.see(_FRAME, i, box) for i, box in enumerate(boxes)]
    return [fixed.is_fixed_text(spot) for spot in spots]


def test_a_still_box_with_no_vehicle_is_a_caption():
    assert all(_watch([], [(10, 10, 90, 30)] * 6))


def test_a_parked_cars_plate_is_kept():
    assert not any(_watch([(0, 0, 200, 100)], [(10, 10, 90, 30)] * 6))


def test_a_moving_plate_is_never_questioned():
    assert not any(_watch([], [(x, 10, x + 40, 30) for x in range(0, 300, 50)]))


def test_nothing_is_dropped_without_a_vehicle_detector():
    fixed = FixedTextFilter(None)
    spot = [fixed.see(_FRAME, i, (10, 10, 90, 30)) for i in range(6)][-1]
    assert not fixed.is_fixed_text(spot) and fixed.dropped() == 0


def test_the_more_confident_reading_of_a_dark_plate_wins():
    class _Recognizer:
        config = SimpleNamespace(image_color_mode="rgb")

        def run(self, crop, return_confidence=False):
            inverted = crop[0, 0, 0] > 128
            text, sure = ("ABC123", 0.9) if inverted else ("A8C1Z3", 0.5)
            return [SimpleNamespace(plate=text, char_probs=np.full(len(text), sure))]

    backend = object.__new__(plate_reader._FastPlateOcrBackend)
    backend._recognizer, backend._detector = _Recognizer(), None
    assert [r[0] for r in backend.ocr(_plate(10, 240))] == ["ABC123"]
    assert [r[0] for r in backend.ocr(_plate(70, 10))] == ["A8C1Z3"]


def test_a_video_read_leaves_out_the_caption(monkeypatch):
    class _Ocr:
        name, available = "fake", True

        def ocr(self, image):
            return [("CAM01", 0.9, (10, 10, 80, 20))]

    class _Source:
        frames = 6

        def read(self):
            self.frames -= 1
            return self.frames >= 0, _FRAME

        def grab(self):
            return True

    reader = plate_reader.PlateReader(vehicle_finder=lambda frame: [])
    reader._ocr = _Ocr()
    monkeypatch.setattr(reader, "_upscale", lambda crop: crop)
    frames, _, _, examined = reader._sample_video(_Source(), 1, 10, None)
    assert examined == 6 and not frames and reader._fixed_dropped == 1
