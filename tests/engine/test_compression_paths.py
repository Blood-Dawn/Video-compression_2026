"""
tests/engine/test_compression_paths.py

Every way of compressing (Start, Auto-compress, Demo) must give the same
picture, and mode 2 must never degrade to mode 3. Found on 2026-11-25:

  * Mode 2 used a black background until the scene had a fully quiet gap. A
    swaying branch meant no gap ever came, so mode 2 looked exactly like mode 3.
  * Only the demo renderer drew boxes; Start and Auto-compress never did, and
    YOLO (person / vehicle labels for search) was off unless ticked.

Author: Bloodawn (KheivenD), 2026-11-25.
"""
import numpy as np
import cv2

from surveillance.engine.compression.roi_encoder import draw_corner_overlay, draw_labeled_boxes, _box_color
from surveillance.engine.motion.background_plate import BackgroundPlate, median_of
from surveillance.engine.pipeline import pipeline as P


def test_background_plate_ignores_moving_objects():
    plate = BackgroundPlate(fps=10)
    bg = np.full((40, 40, 3), 100, np.uint8)
    rng = np.random.default_rng(3)
    for _ in range(200):
        frame = bg.copy()
        x = int(rng.integers(0, 36))
        frame[10:20, x:x + 4] = 250          # something always moving
        plate.learn(frame)
    # The plate is the empty scene, with nothing blended into it.
    assert np.array_equal(plate.image(), bg)


def test_background_plate_leaves_out_a_known_waiting_car():
    plate = BackgroundPlate(fps=10)
    bg = np.full((40, 40, 3), 100, np.uint8)
    for _ in range(20):
        plate.learn(bg)
    waiting = bg.copy()
    waiting[10:20, 5:15] = 250
    for _ in range(300):                     # far longer than the window
        plate.learn(waiting, exclude=[(5, 10, 10, 10)])
    assert np.array_equal(plate.image(), bg)


def test_median_of_nine_matches_numpy():
    rng = np.random.default_rng(1)
    frames = [rng.integers(0, 256, (16, 16, 3), np.uint8) for _ in range(9)]
    assert np.array_equal(median_of(frames), np.median(np.stack(frames), axis=0))


def test_overlay_draws_class_label_with_its_own_color():
    img = np.zeros((540, 960, 3), np.uint8)
    draw_labeled_boxes(img, [(100, 100, 80, 160)], ["person"])
    assert tuple(int(v) for v in img[100, 140]) == _box_color("person")   # top edge
    assert _box_color("car") != _box_color("person") != _box_color("")


def test_corner_overlay_uses_the_given_time_text():
    a = np.zeros((540, 960, 3), np.uint8)
    b = np.zeros((540, 960, 3), np.uint8)
    draw_corner_overlay(a, "MODE 2 - SMART", 5, "00:01:05")
    draw_corner_overlay(b, "MODE 2 - SMART", 5)
    assert not np.array_equal(a, b)


def test_auto_yolo_respects_the_opt_out(monkeypatch):
    monkeypatch.setenv("SVCS_NO_AUTO_YOLO", "1")
    assert P._yolo_model_available() is False


def test_every_entry_point_passes_the_same_overlay_switch():
    from pathlib import Path
    src = Path(P.__file__).resolve().parents[3]
    runner = (src / "surveillance" / "server" / "services" / "pipeline_runner.py").read_text(encoding="utf-8")
    auto = (src / "surveillance" / "server" / "services" / "autocompress_runner.py").read_text(encoding="utf-8")
    demo = (src / "surveillance" / "demo" / "run_demo.py").read_text(encoding="utf-8")
    assert 'overlays=bool(config.get("overlays", False))' in runner
    assert "overlays=_overlays" in auto
    assert "overlays=False" in demo            # the demo renderer draws its own
    assert 'object_filter=config.get("object_filter", True)' in runner


def test_yolo_answer_is_reused_for_the_same_object_for_a_few_frames():
    from surveillance.engine.detection.object_filter import ObjectFilter

    class R:
        def __init__(self, x):
            self.x, self.y, self.w, self.h, self.area = x, 10, 60, 120, 7200

    f = ObjectFilter.__new__(ObjectFilter)
    f._available, f.use_suppression, f.min_box_px = True, False, 4
    f.reclassify_every, f._label_cache, f._frame_no = 5, [], 0
    calls = []
    f._classify_box_labels = lambda frame, x, y, w, h: (calls.append(x) or {"person"}, False)
    frame = np.zeros((200, 300, 3), np.uint8)
    for step in range(10):
        kept = f.filter(frame, [R(20 + step)])      # moves 1 px per frame
        assert len(kept) == 1 and f.last_detected_classes[0] == {"person"}
    assert len(calls) == 2                          # frames 1 and 6, not all 10


def _clip(path, level):
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (64, 48))
    for _ in range(40):
        w.write(np.full((48, 64, 3), level, np.uint8))
    w.release()


def test_auto_denoise_only_for_dark_footage(tmp_path):
    dark, bright = tmp_path / "dark.mp4", tmp_path / "bright.mp4"
    _clip(dark, 20)
    _clip(bright, 140)
    assert P._resolve_denoise("auto", "mode2", str(dark)) == "hqdn3d"
    assert P._resolve_denoise("auto", "mode2", str(bright)) == ""
    assert P._resolve_denoise("auto", "mode0", str(dark)) == ""        # mode 0 keeps every pixel
    assert P._resolve_denoise("auto", "mode2", 0) == ""                # live camera index
    assert P._resolve_denoise("atadenoise", "mode1", str(bright)) == "atadenoise"
    assert P._resolve_denoise("", "mode1", str(dark)) == ""
