"""Parked and other still things can be searched for (12/27 report: "gray car"
was found but "parked truck" was not, in the same video)."""
import subprocess

import numpy as np
import pytest

from surveillance.engine.search import still_scene
from surveillance.engine.search.object_detector import Found
from surveillance.engine.search import model_files
from surveillance.media.ffmpeg import ffmpeg_path
from surveillance.server.services import deep_search, nl_query, visual_search
from surveillance.storage import box_track
from surveillance.storage.db import deep_objects, initialize_database, insert_segment


class FakeModel:
    """Red things point one way, everything else another."""

    def embed_images(self, images):
        out = np.zeros((len(images), 768), dtype=np.float32)
        for i, image in enumerate(images):
            red = image[..., 2].mean() > 150 and image[..., 1].mean() < 100
            out[i, 0 if red else 1] = 1.0
        return out

    def embed_text(self, text):
        out = np.zeros(768, dtype=np.float32)
        out[0 if "red" in text else 1] = 1.0
        return out


class ColourModel:
    """Vectors are just the mean (blue, green, red) of a picture."""
    model_id = model_files.MODEL_ID
    _NAMES = {"red": (0, 0, 1), "blue": (1, 0, 0)}

    def embed_images(self, images):
        means = np.array([image.reshape(-1, 3).mean(axis=0) for image in images], dtype=np.float32)
        return means / np.linalg.norm(means, axis=1, keepdims=True)

    def embed_text(self, text):
        for name, vector in self._NAMES.items():
            if name in text:
                return np.array(vector, dtype=np.float32)
        return np.array((0, 1, 0), dtype=np.float32)


def _video(path, colour):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={colour}:s=320x180:d=4:r=5",
                    "-pix_fmt", "yuv420p", str(path)], check=True)


@pytest.mark.parametrize("phrase", ["parked truck", "stationary truck", "the truck that is parked"])
def test_a_motion_word_does_not_empty_a_smart_search(tmp_path, phrase):
    db = tmp_path / "metadata.db"
    initialize_database(db)
    insert_segment(timestamp="20261227T140009Z", camera_id="G424_parking-lot-rows", target_detected=True,
                   roi_count=1, file_size=1, duration=15.0, file_path="a.mp4", db_path=db,
                   object_type="vehicle", object_classes='["car", "truck"]')
    found = nl_query.search(phrase, str(db))
    assert found["count"] == 1
    assert found["explain"]["motion"] == "still"


def test_parked_on_its_own_asks_for_vehicles(tmp_path):
    explain = nl_query.parse("parked")["explain"]
    assert explain["classes"] == ["car"]


def test_still_scene_drops_what_moves_and_keeps_what_does_not():
    scene = still_scene.StillScene()
    for i in range(40):
        frame = np.zeros((120, 160, 3), np.uint8)
        frame[80:110, 10:50] = (0, 0, 255)          # parked
        frame[20:40, i * 3:i * 3 + 20] = 255        # driving past
        scene.add(frame)
    picture = scene.picture()
    assert picture[95, 30].tolist() == [0, 0, 255]
    assert picture[20:40].max() == 0


def test_the_still_picture_goes_when_its_clip_is_erased(tmp_path):
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"x")
    still_scene.save(clip, np.zeros((20, 30, 3), np.uint8))
    assert still_scene.load(clip).shape == (20, 30, 3)
    box_track.remove(clip)
    assert still_scene.load(clip) is None


class ParkedDetector:
    """Sees a red truck only where there is red in the picture."""

    def infer(self, frame):
        red = (frame[..., 2] > 150) & (frame[..., 1] < 100)
        if not red.any():
            return []
        ys, xs = np.nonzero(red)
        return [Found("truck", 0.9, (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))]


def _clip(path, filters="null"):
    subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", f"color=black:s=320x240:d=2,{filters}",
                    "-pix_fmt", "yuv420p", str(path)], check=True, timeout=60)


def test_deep_search_finds_a_truck_the_compressed_video_no_longer_shows(tmp_path, monkeypatch):
    monkeypatch.setattr(deep_search, "allowed_media_roots", lambda: [tmp_path.resolve()])
    clip = tmp_path / "mode3.mp4"
    _clip(clip)                                      # parked things are blacked out
    picture = np.zeros((240, 320, 3), np.uint8)
    picture[100:180, 20:140] = (0, 0, 255)
    still_scene.save(clip, picture)
    db = tmp_path / "metadata.db"
    deep_search.scan_video(db, clip.resolve(), FakeModel(), ParkedDetector())
    found = deep_search.search(db, {"q": "parked red truck"}, FakeModel)["results"]
    assert [(r["name"], r["moved"], r["from_still"]) for r in found] == [("truck", 0, 1)]
    assert found[0]["last_s"] == pytest.approx(2.0, abs=0.2)


def test_a_truck_the_video_shows_is_not_listed_twice(tmp_path):
    clip = tmp_path / "mode0.mp4"
    _clip(clip, "drawbox=x=20:y=100:w=120:h=80:color=red:t=fill")
    picture = np.zeros((240, 320, 3), np.uint8)
    picture[100:180, 20:140] = (0, 0, 255)
    still_scene.save(clip, picture)
    db = tmp_path / "metadata.db"
    video_id = deep_search.scan_video(db, clip.resolve(), FakeModel(), ParkedDetector())
    assert len(deep_objects.objects(db, video_id)) == 1


def test_motion_words_set_the_movement_filter():
    assert deep_search.movement_in("parked truck") == "still"
    assert deep_search.movement_in("car driving away") == "moving"
    assert deep_search.movement_in("red truck") == ""


def test_picture_search_ranks_by_the_uploaded_picture(tmp_path, monkeypatch):
    from surveillance.storage.db import vectors
    monkeypatch.setattr(visual_search, "is_path_allowed", lambda path, roots: True)
    monkeypatch.setattr(visual_search, "_detector", lambda: None)
    db = tmp_path / "metadata.db"
    initialize_database(db)
    for name, colour in (("a", "red"), ("b", "blue")):
        _video(tmp_path / f"{name}.mp4", colour)
        insert_segment(timestamp="20261201T120000Z", camera_id=name, target_detected=True,
                       roi_count=1, file_size=1, duration=4.0, file_path=f"{name}.mp4", db_path=db)
    vectors.ensure_tables(db)
    visual_search.index_pending(db, ColourModel())
    blue = np.full((50, 50, 3), (255, 0, 0), np.uint8)
    out = visual_search.search_picture(blue, db, ColourModel())
    assert [s["camera_id"] for s in out["segments"]] == ["b", "a"]


def test_a_match_from_the_still_picture_has_a_thumbnail(tmp_path, monkeypatch):
    from surveillance.server.app import app
    from surveillance.server.routes import visual_search_bp
    from surveillance.storage.db import vectors
    monkeypatch.setattr(visual_search, "is_path_allowed", lambda path, roots: True)
    monkeypatch.setattr(visual_search, "_detector", lambda: None)
    db = tmp_path / "metadata.db"
    monkeypatch.setattr(visual_search_bp, "_archive_db", lambda: db)
    initialize_database(db)
    _clip(tmp_path / "a.mp4")
    still_scene.save(tmp_path / "a.mp4", np.full((240, 320, 3), (0, 0, 255), np.uint8))
    insert_segment(timestamp="20261201T120000Z", camera_id="a", target_detected=True,
                   roi_count=1, file_size=1, duration=2.0, file_path="a.mp4", db_path=db)
    vectors.ensure_tables(db)
    visual_search.index_pending(db, ColourModel())
    out = visual_search.search_picture(np.full((40, 40, 3), (0, 0, 255), np.uint8), db, ColourModel())
    assert out["segments"][0]["seek_seconds"] == 0
    picture = app.test_client().get(f"/api/visual_search/thumb?id={out['segments'][0]['moment_id']}")
    assert picture.status_code == 200 and picture.data[:2] == b"\xff\xd8"
