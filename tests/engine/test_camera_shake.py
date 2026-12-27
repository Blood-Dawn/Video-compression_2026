"""A wobbling camera must not turn still objects into motion, a real mover must
survive, and a camera that pans keeps whole frames instead of fragments."""
import cv2
import numpy as np
import pytest

from surveillance.engine.motion.background_subtraction import BackgroundSubtractor


def _scene(seed=0):
    """A still scene full of hard edges, with margin to move the view around."""
    rng = np.random.default_rng(seed)
    img = np.full((560, 900, 3), 110, np.uint8)
    for _ in range(140):
        x, y = int(rng.integers(0, 860)), int(rng.integers(0, 520))
        w, h = int(rng.integers(10, 50)), int(rng.integers(10, 50))
        shade = tuple(int(v) for v in rng.integers(0, 255, 3))
        cv2.rectangle(img, (x, y), (x + w, y + h), shade, -1)
    return cv2.GaussianBlur(img, (3, 3), 0)


def _view(scene, dx, dy):
    shift = np.float32([[1, 0, dx - 80], [0, 1, dy - 40]])
    return cv2.warpAffine(scene, shift, (640, 480), flags=cv2.INTER_LINEAR)


def _wobble(i):
    """Still for a moment, then gusts: positions the model has not seen."""
    if i < 40:
        return 0.0, 0.0
    return 3.5 * np.sin(i * 0.9), 2.5 * np.sin(i * 1.3 + 1)


def _run(subtractor, frames):
    return [subtractor.apply(f) for f in frames]


def _false_share(steady_camera):
    scene = _scene()
    sub = BackgroundSubtractor(steady_camera=steady_camera)
    masks = _run(sub, (_view(scene, *_wobble(i)) for i in range(90)))
    return float(np.mean([(m > 0).mean() for m in masks[45:]]))


def test_wobble_stops_reading_as_motion():
    raw, lined_up = _false_share(False), _false_share(True)
    assert raw > 0.02
    assert lined_up < raw / 10


def test_a_mover_is_still_found_on_a_wobbling_camera():
    scene = _scene()
    sub = BackgroundSubtractor()
    for i in range(90):
        frame = _view(scene, *_wobble(i))
        x = 40 + (i - 60) * 12
        if i >= 60:
            cv2.rectangle(frame, (x, 200), (x + 60, 260), (255, 255, 255), -1)
        mask = sub.apply(frame)
        if i >= 62:
            assert (mask[205:255, x + 5:x + 55] > 0).mean() > 0.8, i


def test_a_steady_camera_gives_the_same_mask_as_before():
    scene = _scene()
    frames = []
    for i in range(40):
        frame = _view(scene, 0, 0)
        cv2.circle(frame, (20 + i * 10, 240), 25, (20, 200, 250), -1)
        frames.append(frame)
    plain = _run(BackgroundSubtractor(steady_camera=False), frames)
    checked = _run(BackgroundSubtractor(), frames)
    assert all(np.array_equal(a, b) for a, b in zip(plain, checked))


@pytest.mark.parametrize("step", [6, 40])
def test_a_panning_camera_keeps_the_whole_frame(step):
    scene = cv2.resize(_scene(), (2400, 560))
    sub = BackgroundSubtractor(relearn_frames=10)
    _run(sub, (_view(scene, 0, 0) for _ in range(20)))
    full = 0
    for i in range(1, 16):
        mask = sub.apply(_view(scene, -step * i, 0))
        full += bool(sub.camera_moving) and bool((mask == 255).all())
    assert full >= 8
    # Once it stops, the new view is learned and the frame goes quiet again.
    for _ in range(60):
        mask = sub.apply(_view(scene, -step * 15, 0))
    assert not sub.camera_moving
    assert (mask > 0).mean() < 0.01
