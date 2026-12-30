"""Deep search engine: detector decoding, colour naming and tracking."""
import io
import shutil
import subprocess

import numpy as np
import pytest

from surveillance.engine.search import colors, deep_scan
from surveillance.engine.search import object_detector
from surveillance.engine.search.object_detector import (
    DFineDetector, Found, SplitDetector, _merge, decode, load_detector, tiles)
from surveillance.engine.search.tracks import Tracker
from surveillance.media.ffmpeg import ffmpeg_path

_FRAME = np.zeros((720, 1280, 3), dtype=np.uint8)


def _raw(rows):
    """Model outputs for [(class index, score logit, cx, cy, w, h)]."""
    logits = np.full((len(rows), 80), -10.0)
    boxes = np.array([row[2:] for row in rows], dtype=np.float32)
    for i, row in enumerate(rows):
        logits[i, row[0]] = row[1]
    return logits, boxes


def test_decode_keeps_one_box_per_vehicle_and_drops_specks():
    logits, boxes = _raw([(2, 3.0, 0.5, 0.5, 0.2, 0.2), (7, 2.0, 0.5, 0.5, 0.2, 0.2),
                          (0, 3.0, 0.1, 0.1, 0.005, 0.005), (56, 3.0, 0.3, 0.3, 0.2, 0.2),
                          (0, 3.0, 0.5, 0.5, 0.1, 0.2)])
    found = decode(logits, boxes, 1280, 720, 0.5)
    assert sorted(f.name for f in found) == ["car", "person"]


def test_colours_of_a_car_and_of_a_persons_clothes():
    red = np.full((100, 200, 3), (30, 30, 200), dtype=np.uint8)
    assert max(colors.regions("car", red)["body"].items(), key=lambda kv: kv[1])[0] == "red"
    person = np.zeros((200, 80, 3), dtype=np.uint8)
    person[:100] = (235, 235, 235)      # white top over black trousers
    person[100:] = (10, 10, 10)
    parts = colors.regions("person", person)
    assert parts["top"]["white"] > 0.9 and parts["legs"]["black"] > 0.9
    assert colors.average([parts, parts])["top"] == {"white": 1.0}


def _car(x, name="car", score=0.9):
    return Found(name, score, (x, 300, x + 100, 360))


def test_a_fast_car_stays_one_appearance():
    tracker = Tracker()
    for i in range(6):
        tracker.update(i * 0.5, [_car(100 + i * 150, "truck" if i == 3 else "car")], _FRAME)
    [track] = tracker.results()
    assert (track.name, track.first, track.last, track.moved) == ("car", 0.0, 2.5, True)
    assert len(track.views) == 3


def test_a_parked_car_that_is_briefly_hidden_is_not_counted_twice():
    tracker = Tracker()
    for seconds in (0.0, 0.5, 30.0, 30.5):
        tracker.update(seconds, [_car(400)], _FRAME)
    [track] = tracker.results()
    assert not track.moved and track.last == 30.5


def test_people_and_cars_are_never_joined_and_one_weak_blip_is_ignored():
    tracker = Tracker()
    tracker.update(0.0, [_car(400)], _FRAME)
    tracker.update(0.5, [_car(400), Found("person", 0.55, (400, 300, 500, 360))], _FRAME)
    assert [t.name for t in tracker.results()] == ["car"]


def test_two_people_who_cross_keep_their_own_appearance():
    def scene(red_x, blue_x):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[300:460, red_x:red_x + 60] = (30, 30, 200)
        frame[300:460, blue_x:blue_x + 60] = (200, 30, 30)
        return frame

    tracker = Tracker()
    # They swap places between two samples, so position alone would swap them.
    for i, (red_x, blue_x) in enumerate([(400, 480), (400, 480), (480, 400), (480, 400)]):
        boxes = [Found("person", 0.9, (x, 300, x + 60, 460)) for x in (red_x, blue_x)]
        tracker.update(i * 0.5, boxes, scene(red_x, blue_x))
    assert len(tracker.results()) == 2
    for track in tracker.results():
        first, last = track.views[0].image, track.views[-1].image
        assert track.box[0] == (480 if first[80, 30, 2] > 100 else 400)
        assert abs(int(first[80, 30, 2]) - int(last[80, 30, 2])) < 10


def test_an_unsure_box_carries_an_appearance_on_but_never_starts_one():
    tracker = Tracker()
    tracker.update(0.0, [_car(400)], _FRAME)
    tracker.update(0.5, [_car(400, score=0.55), Found("person", 0.55, (0, 0, 50, 90))], _FRAME)
    [track] = tracker.tracks
    assert track.name == "car" and track.hits == 2


def test_read_ppm_stops_at_a_short_picture():
    stream = io.BytesIO(b"P6\n2 1\n255\n" + bytes([255, 0, 0, 0, 0, 255]) + b"P6\n2 1\n255\nxx")
    first = deep_scan.read_ppm(stream)
    assert first.tolist() == [[[0, 0, 255], [255, 0, 0]]]       # BGR
    assert deep_scan.read_ppm(stream) is None


@pytest.mark.skipif(not shutil.which(ffmpeg_path()), reason="FFmpeg is not installed")
def test_a_ten_bit_video_is_read_to_the_end(tmp_path):
    clip = tmp_path / "hdr.mkv"
    subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i",
                    "testsrc=size=320x240:rate=10:duration=3", "-pix_fmt", "yuv420p10le",
                    "-c:v", "ffv1", str(clip)], check=True, timeout=60)
    frames = list(deep_scan.stream_frames(clip))
    assert len(frames) >= 6
    assert all(frame.shape == (240, 320, 3) and frame.dtype == np.uint8 for _, frame in frames)


class _Model:
    """Stands in for ONNX Runtime: one car in the middle of every picture given."""

    def run(self, _outputs, feed):
        count = len(feed["pixel_values"])
        logits, boxes = _raw([(2, 3.0, 0.5, 0.5, 0.2, 0.2)])
        return np.repeat(logits[None], count, 0), np.repeat(boxes[None], count, 0)


def _detector(model):
    detector = DFineDetector.__new__(DFineDetector)
    detector._session, detector.confidence = model, 0.5
    return detector


def test_a_large_picture_is_also_read_in_overlapping_pieces():
    pieces = tiles(1920, 1080)
    assert len(pieces) == 6
    covered = np.zeros((1080, 1920), dtype=bool)
    for x1, y1, x2, y2 in pieces:
        covered[y1:y2, x1:x2] = True
    assert covered.all()
    found = _detector(_Model()).infer(np.zeros((1080, 1920, 3), dtype=np.uint8))
    assert len(found) == 7      # the whole picture's car and one in each piece


def test_a_small_picture_is_read_once():
    assert tiles(640, 360) == []
    assert len(_detector(_Model()).infer(np.zeros((360, 640, 3), dtype=np.uint8))) == 1


def test_the_same_car_seen_by_two_pieces_is_counted_once():
    twice = [(0, _car(100)), (1, _car(104, score=0.6))]
    assert _merge(twice) == [_car(100)]


def test_two_people_overlapping_in_one_piece_stay_two():
    adult = Found("person", 0.9, (100, 100, 180, 320))
    child = Found("person", 0.8, (110, 220, 150, 318))
    assert len(_merge([(2, adult), (2, child)])) == 2


def test_split_detector_takes_each_kind_from_its_own_model():
    class Says:
        def __init__(self, *names):
            self.found = [Found(n, 0.9, (0, 0, 50, 50)) for n in names]

        def infer(self, frame):
            return self.found

    split = SplitDetector(Says("person", "car", "dog"), Says("person", "truck", "bicycle"))
    assert [f.name for f in split.infer(None)] == ["person", "dog", "truck", "bicycle"]


def test_load_detector_stays_stock_without_the_vehicle_file(tmp_path, monkeypatch):
    made = []
    monkeypatch.setattr(object_detector, "create_session",
                        lambda path, options=None: made.append(path))
    stock = load_detector(tmp_path / "stock.onnx", tmp_path / "missing.onnx")
    assert isinstance(stock, DFineDetector) and len(made) == 1
    (tmp_path / "vehicles.onnx").write_bytes(b"x")
    split = load_detector(tmp_path / "stock.onnx", tmp_path / "vehicles.onnx")
    assert isinstance(split, SplitDetector) and split.vehicles.confidence == 0.6
