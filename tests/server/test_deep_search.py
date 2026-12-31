"""Deep search: scanning a video, filtering what was seen, and the routes."""
import subprocess

import numpy as np
import pytest

from surveillance.engine.search.object_detector import Found
from surveillance.media.ffmpeg import ffmpeg_path
from surveillance.server.app import app
from surveillance.server.services import deep_search
from surveillance.storage.db import deep_objects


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


class FakeDetector:
    """A red car on the left and a person in white on the right."""

    def infer(self, frame):
        return [Found("car", 0.9, (20, 100, 140, 180)), Found("person", 0.9, (220, 60, 270, 200))]


@pytest.fixture
def scanned(tmp_path, monkeypatch):
    monkeypatch.setattr(deep_search, "allowed_media_roots", lambda: [tmp_path.resolve()])
    video = tmp_path / "yard.mp4"
    # A red block and a white block on black, two seconds.
    subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i",
                    "color=black:s=320x240:d=2,drawbox=x=20:y=100:w=120:h=80:color=red:t=fill,"
                    "drawbox=x=220:y=60:w=50:h=140:color=white:t=fill",
                    "-pix_fmt", "yuv420p", str(video)], check=True, timeout=60)
    db = tmp_path / "metadata.db"
    video_id = deep_search.scan_video(db, video.resolve(), FakeModel(), FakeDetector())
    return db, video, video_id


def _names(db, **asked):
    return [r["name"] for r in deep_search.search(db, asked, FakeModel)["results"]]


def test_scan_stores_one_row_per_object(scanned):
    db, video, video_id = scanned
    rows = deep_objects.objects(db, video_id)
    assert sorted(r["name"] for r in rows) == ["car", "person"]
    assert deep_objects.videos(db)[0]["objects"] == 2


def test_filters_choose_what_is_shown(scanned):
    db, *_ = scanned
    assert _names(db, kind="vehicle") == ["car"]
    assert _names(db, colors={"body": "red"}) == ["car"]
    assert _names(db, colors={"top": "white"}) == ["person"]
    assert _names(db, colors={"top": "red"}) == []
    assert _names(db, movement="moving") == []
    assert _names(db, from_s=60.0) == []
    assert _names(db, plate="ABC") == []


def test_a_description_ranks_and_find_similar_leaves_out_the_picked_one(scanned):
    db, _, video_id = scanned
    assert _names(db, q="red car")[0] == "car"
    car = next(r for r in deep_objects.objects(db, video_id) if r["name"] == "car")
    assert _names(db, like=car["id"], weak=True) == ["person"]


def test_weak_matches_are_hidden_until_asked_for(scanned):
    db, _, video_id = scanned
    found = deep_search.search(db, {"q": "red car"}, FakeModel)
    assert [r["name"] for r in found["results"]] == ["car"]
    assert (found["total"], found["weak"]) == (1, 1)
    everything = deep_search.search(db, {"q": "red car", "weak": True}, FakeModel)
    assert [(r["name"], r["weak"]) for r in everything["results"]] == [("car", False), ("person", True)]
    car = next(r for r in deep_objects.objects(db, video_id) if r["name"] == "car")
    assert _names(db, like=car["id"]) == []    # a person is not a weak copy of a car


def test_a_plain_word_goes_by_what_the_detector_saw(scanned):
    db, *_ = scanned
    assert _names(db, q="a parked car") == ["car"]
    assert _names(db, q="person") == ["person"]
    assert _names(db, q="dog") == []


def test_scanning_again_replaces_and_a_deleted_video_takes_its_rows_with_it(scanned):
    db, video, _ = scanned
    deep_search.scan_video(db, video.resolve(), FakeModel(), FakeDetector())
    assert len(deep_objects.objects(db)) == 2
    video.unlink()
    assert deep_search.status(db)["videos"] == []
    assert deep_objects.objects(db) == []


def test_only_videos_in_the_media_folders_can_be_scanned(tmp_path, monkeypatch):
    inside = tmp_path / "media"
    inside.mkdir()
    monkeypatch.setattr(deep_search, "allowed_media_roots", lambda: [inside.resolve()])
    for folder in (inside, tmp_path):
        (folder / "a.mp4").write_bytes(b"x")
    (inside / "notes.txt").write_text("x")
    assert deep_search.resolve_video(str(inside / "a.mp4"))
    for bad in (tmp_path / "a.mp4", inside / "notes.txt", inside / "gone.mp4", ""):
        assert deep_search.resolve_video(str(bad)) is None


def test_routes_refuse_bad_values_and_unknown_videos(monkeypatch):
    client = app.test_client()
    assert client.get("/api/deep_search?kind=plane").status_code == 400
    assert client.get("/api/deep_search?body=teal").status_code == 400
    assert client.get("/api/deep_search?from=abc").status_code == 400
    monkeypatch.setattr(deep_search, "installed", lambda: True)
    answer = client.post("/api/deep_search/scan", json={"path": "/etc/passwd"})
    assert answer.status_code == 400
