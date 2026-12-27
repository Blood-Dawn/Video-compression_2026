"""A box on something that went nowhere is not shown; a mover's box is."""
import cv2
import numpy as np

from surveillance.engine.detection.still_boxes import StillCheck


def _scene():
    rng = np.random.default_rng(1)
    img = np.full((480, 640, 3), 100, np.uint8)
    for _ in range(220):
        x, y = int(rng.integers(0, 620)), int(rng.integers(0, 460))
        cv2.rectangle(img, (x, y), (x + int(rng.integers(8, 30)), y + 12),
                      tuple(int(v) for v in rng.integers(0, 255, 3)), -1)
    return img


def _feed(check, frames):
    for frame in frames:
        check.observe(frame)


def test_a_parked_thing_on_a_wobbling_camera_is_still():
    check, scene = StillCheck(30), _scene()
    _feed(check, (np.roll(scene, (i % 3) * 2, axis=1) for i in range(75)))
    assert check.is_still((100, 100, 160, 120), pad=20)


def test_a_mover_is_not_still():
    check, scene = StillCheck(30), _scene()
    frames = []
    for i in range(75):
        frame = scene.copy()
        cv2.rectangle(frame, (60 + i * 4, 200), (140 + i * 4, 260), (255, 255, 255), -1)
        frames.append(frame)
    _feed(check, frames)
    assert not check.is_still((60 + 74 * 4 - 20, 180, 120, 100), pad=20)


def test_a_small_mover_in_a_big_box_counts():
    check, scene = StillCheck(30), _scene()
    frames = []
    for i in range(75):
        frame = scene.copy()
        cv2.rectangle(frame, (80 + i * 2, 160), (104 + i * 2, 200), (0, 0, 0), -1)
        frames.append(frame)
    _feed(check, frames)
    assert not check.is_still((60, 80, 300, 200), pad=20)


def test_no_history_means_no_verdict():
    check = StillCheck(30)
    _feed(check, [_scene()] * 10)
    assert not check.is_still((100, 100, 160, 120))
