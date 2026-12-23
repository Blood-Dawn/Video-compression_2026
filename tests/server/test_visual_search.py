"""
Search by picture, end to end with real FFmpeg decoding and a stand-in model
that "sees" only the colour of a picture, so no download is needed.
"""
import shutil
import subprocess

import numpy as np
import pytest

from surveillance.engine.search import model_files
from surveillance.server.app import app as flask_app
from surveillance.server.services import visual_search
from surveillance.server.services.nl_query import split_filters
from surveillance.storage.db import initialize_database, insert_segment, vectors
from surveillance.storage.db.schema import get_connection

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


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


@pytest.fixture
def archive(tmp_path, monkeypatch):
    monkeypatch.setattr(visual_search, "is_path_allowed", lambda path, roots: True)
    db = tmp_path / "metadata.db"
    initialize_database(db)
    for name, colour, camera in (("a", "red", "cam1"), ("b", "blue", "cam2")):
        _video(tmp_path / f"{name}.mp4", colour)
        insert_segment(timestamp="20261201T120000Z", camera_id=camera, target_detected=True,
                       roi_count=1, file_size=1, duration=4.0, file_path=f"{name}.mp4", db_path=db)
    return db


def test_split_filters_keeps_descriptive_words_for_the_model():
    out = split_filters("red truck at night after 9pm on cam2")
    assert out["rest"] == "red truck at night"
    assert out["explain"] == {"after_hour": 21, "camera": "2"}
    assert len(out["clauses"]) == 2


@needs_ffmpeg
def test_the_closest_looking_clip_comes_first(archive):
    model = ColourModel()
    visual_search.index_pending(archive, model)
    assert vectors.counts(archive, model.model_id) == (2, 2)
    assert [s["file_path"] for s in visual_search.search("red truck", archive, model)["segments"]] == ["a.mp4", "b.mp4"]
    assert visual_search.search("blue van", archive, model)["segments"][0]["file_path"] == "b.mp4"


@needs_ffmpeg
def test_exact_words_filter_before_ranking(archive):
    model = ColourModel()
    visual_search.index_pending(archive, model)
    found = visual_search.search("red truck on cam2", archive, model)
    assert [s["file_path"] for s in found["segments"]] == ["b.mp4"]


@needs_ffmpeg
def test_hidden_and_encrypted_clips_lose_their_vectors(archive):
    model = ColourModel()
    visual_search.index_pending(archive, model)
    with get_connection(archive) as conn:
        conn.execute("UPDATE segments SET hidden = 1 WHERE file_path = 'a.mp4'")
        conn.execute("UPDATE segments SET file_path = 'b.mp4.enc' WHERE file_path = 'b.mp4'")
    assert visual_search.search("red", archive, model)["count"] == 0
    visual_search.index_pending(archive, model)
    with get_connection(archive) as conn:
        assert conn.execute("SELECT COUNT(*) FROM visual_vectors").fetchone()[0] == 0


def test_a_broken_clip_is_noted_and_not_retried(archive, tmp_path):
    (tmp_path / "a.mp4").write_bytes(b"not a video")
    (tmp_path / "b.mp4").unlink()
    model = ColourModel()
    results = []
    visual_search.index_pending(archive, model, results.append)
    assert results == [False, False]
    # The unreadable clip is done; the missing one waits for its file to return.
    assert [row[1] for row in vectors.pending(archive, model.model_id)] == ["b.mp4"]


@needs_ffmpeg
def test_a_result_has_a_thumbnail(archive, monkeypatch):
    model = ColourModel()
    visual_search.index_pending(archive, model)
    moment_id = visual_search.search("red", archive, model)["segments"][0]["moment_id"]
    from surveillance.server.routes import visual_search_bp
    monkeypatch.setattr(visual_search_bp, "_archive_db", lambda: archive)
    client = flask_app.test_client()
    with get_connection(archive) as conn:
        ids = [row[0] for row in conn.execute("SELECT id FROM visual_vectors")]
    # Every stored moment has a picture, including ones near the end of a clip.
    assert all(client.get(f"/api/visual_search/thumb?id={i}").status_code == 200 for i in ids)
    reply = client.get(f"/api/visual_search/thumb?id={moment_id}")
    assert reply.status_code == 200 and reply.data[:2] == b"\xff\xd8"
    assert client.get("/api/visual_search/thumb?id=999999").status_code == 404


@needs_ffmpeg
def test_a_model_error_leaves_clips_to_be_retried(archive):
    class Broken(ColourModel):
        def embed_images(self, images):
            raise RuntimeError("model failed")

    with pytest.raises(RuntimeError):
        visual_search.index_pending(archive, Broken())
    assert vectors.counts(archive, Broken.model_id) == (0, 2)


def test_search_says_when_the_model_is_not_installed(monkeypatch):
    monkeypatch.setattr(model_files, "installed", lambda folder=None: False)
    client = flask_app.test_client()
    assert client.get("/api/visual_search?q=red").status_code == 409
    assert client.get("/api/visual_search").status_code == 400
    assert client.post("/api/visual_search/index").status_code == 409
    assert client.get("/api/visual_search/status").get_json()["installed"] is False


def test_setup_and_indexing_need_the_password_not_a_device_token(monkeypatch):
    from flask import jsonify
    from surveillance.server.routes import visual_search_bp
    monkeypatch.setattr(visual_search_bp, "refuse_device_token", lambda message: (jsonify(error=message), 403))
    client = flask_app.test_client()
    assert client.post("/api/visual_search/setup").status_code == 403
    assert client.post("/api/visual_search/index").status_code == 403


@needs_ffmpeg
def test_missing_top_matches_do_not_hide_clips_further_down(archive, tmp_path):
    for name in ("c", "d"):
        _video(tmp_path / f"{name}.mp4", "red")
        insert_segment(timestamp="20261201T120000Z", camera_id="cam1", target_detected=True,
                       roi_count=1, file_size=1, duration=4.0, file_path=f"{name}.mp4", db_path=archive)
    model = ColourModel()
    visual_search.index_pending(archive, model)
    for name in ("a", "c", "d"):  # the red clips, as if their drive were detached
        (tmp_path / f"{name}.mp4").unlink()
    found = visual_search.search("red truck", archive, model, limit=1)
    assert [s["file_path"] for s in found["segments"]] == ["b.mp4"]
