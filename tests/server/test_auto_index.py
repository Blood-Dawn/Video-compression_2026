"""Automatic indexing: which videos get picked up, and when a scan gives way."""
import os
import subprocess
import time

import pytest

from surveillance.media.ffmpeg import ffmpeg_path
from surveillance.server.app import app
from surveillance.server.security.path_safety import allowed_media_roots
from surveillance.server.services import auto_index, deep_search, visual_search
from surveillance.server.state import _state_lock, _status
from surveillance.storage import active_outputs
from surveillance.storage.db import deep_objects, insert_segment, vectors
from surveillance.storage.db.schema import initialize_database

from tests.server.test_deep_search import FakeDetector, FakeModel


class Model(FakeModel):
    model_id = auto_index.model_files.MODEL_ID


def _video(path, seconds=2):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i",
                    f"color=black:s=320x240:d={seconds},drawbox=x=20:y=100:w=120:h=80:color=red:t=fill",
                    "-pix_fmt", "yuv420p", str(path)], check=True, timeout=60)
    return path.resolve()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """An output folder, fake models, and indexing switched on an hour ago."""
    saved = {"enabled": True, "since": time.time() - 3600}
    monkeypatch.delenv("SVCS_AUTO_INDEX", raising=False)
    monkeypatch.delenv("SVCS_INDEX_FOLDERS", raising=False)
    monkeypatch.setattr(auto_index, "get_auto_index_config", lambda: dict(saved))
    monkeypatch.setattr(auto_index, "set_auto_index_config", lambda cfg: saved.update(cfg))
    monkeypatch.setattr(auto_index, "_output_dir", lambda: tmp_path)
    monkeypatch.setattr(auto_index, "SETTLE_SECONDS", 0)
    monkeypatch.setattr(auto_index, "_failed", {})
    monkeypatch.setattr(auto_index, "_detector", FakeDetector)
    monkeypatch.setattr(auto_index.model_files, "installed", lambda: True)
    monkeypatch.setattr(deep_search, "installed", lambda: True)
    monkeypatch.setattr(deep_search, "allowed_media_roots", lambda: [tmp_path.resolve()])
    monkeypatch.setattr(visual_search, "allowed_media_roots", lambda: [tmp_path.resolve()])
    monkeypatch.setattr(visual_search, "get_model", Model)
    monkeypatch.setattr(visual_search, "_detector", lambda: None)
    monkeypatch.setattr(auto_index.known_vehicles, "plate_reader", lambda: None)
    db = tmp_path / "metadata.db"
    initialize_database(db)
    deep_objects.ensure_tables(db)
    return tmp_path, db, saved


def _waiting(folder, db, since=0.0, **more):
    return auto_index.waiting_videos(db, [folder], since, **more)


def test_new_finished_videos_are_picked_up_newest_first(setup):
    folder, db, _ = setup
    old = _video(folder / "a.mp4")
    time.sleep(0.05)
    new = _video(folder / "compressed" / "b.mp4")
    assert _waiting(folder, db) == [new, old]


def test_what_is_not_a_new_finished_recording_is_left_alone(setup, monkeypatch):
    folder, db, _ = setup
    video = _video(folder / "a.mp4")
    for hidden in (".svcs_trash", "hls", "Decrypted"):
        _video(folder / hidden / "x.mp4")
    (folder / "empty.mp4").touch()
    assert _waiting(folder, db) == [video]
    assert _waiting(folder, db, since=time.time() + 60) == []      # arrived before it was on
    monkeypatch.setattr(auto_index, "SETTLE_SECONDS", 30)
    assert _waiting(folder, db) == []                              # may still be written
    assert _waiting(folder, db, now=time.time() + 31) == [video]
    active_outputs.mark_active(video)
    try:
        assert _waiting(folder, db, now=time.time() + 31) == []
    finally:
        active_outputs.mark_done(video)


def test_a_video_is_scanned_once_even_if_replaced_by_a_smaller_copy(setup):
    folder, db, _ = setup
    video = _video(folder / "a.mp4")
    assert auto_index.run_once() is False       # nothing left waiting
    assert [v["path"] for v in deep_objects.videos(db)] == [str(video)]
    assert _waiting(folder, db) == []
    later = time.time() + 5
    os.utime(video, (later, later))
    assert _waiting(folder, db, now=later + 1) == []


def test_a_video_that_grew_during_its_scan_is_scanned_again(setup, monkeypatch):
    folder, db, _ = setup
    video = _video(folder / "a.mp4")

    class Writing(FakeDetector):
        def infer(self, frame):
            later = time.time() + 5
            os.utime(video, (later, later))
            return super().infer(frame)

    monkeypatch.setattr(auto_index, "_detector", Writing)
    auto_index.run_once()
    assert deep_objects.videos(db) == []


def test_state_tells_a_caller_when_a_video_is_finished(setup):
    folder, db, saved = setup
    empty = _video(folder / "a.mp4")
    broken = (folder / "broken.mp4")
    broken.write_bytes(b"not a video")
    assert auto_index.state(db, empty) == "pending"
    auto_index.run_once()
    auto_index.run_once()
    assert auto_index.state(db, empty) == "done"
    assert auto_index.state(db, broken) == "failed"
    saved["enabled"] = False
    assert auto_index.state(db, folder / "other.mp4") == "off"


def test_one_video_per_pass_so_the_newest_is_always_next(setup):
    folder, db, _ = setup
    _video(folder / "a.mp4")
    _video(folder / "b.mp4")
    assert auto_index.run_once() is True
    assert len(deep_objects.videos(db)) == 1
    assert auto_index.run_once() is False
    assert len(deep_objects.videos(db)) == 2


def test_extra_folders_are_watched_and_their_videos_can_play(setup, monkeypatch, tmp_path_factory):
    _, db, _ = setup
    frigate = tmp_path_factory.mktemp("frigate")
    video = _video(frigate / "cam" / "clip.mp4")
    monkeypatch.setenv("SVCS_INDEX_FOLDERS", str(frigate))
    monkeypatch.setattr(deep_search, "allowed_media_roots", allowed_media_roots)
    auto_index.run_once()
    assert [v["path"] for v in deep_objects.videos(db)] == [str(video)]
    assert deep_search.resolve_video(str(video)) == video


def test_new_clips_get_their_pictures_indexed_and_old_ones_do_not(setup):
    folder, db, saved = setup
    video = _video(folder / "a.mp4")
    insert_segment("20261226T120000Z", "cam_00", True, 1, video.stat().st_size, 2.0,
                   str(video), db_path=db)
    vectors.ensure_tables(db)
    saved["since"] = time.time() + 60
    auto_index.run_once()
    assert vectors.counts(db, auto_index.model_files.MODEL_ID) == (0, 1)
    saved["since"] = 0.0
    auto_index.run_once()
    assert vectors.counts(db, auto_index.model_files.MODEL_ID) == (1, 1)


def test_a_scan_gives_way_to_one_started_by_hand_and_is_retried(setup, monkeypatch):
    folder, db, _ = setup
    video = _video(folder / "a.mp4")
    calls = iter([False, False, False])        # free until the scan is under way
    monkeypatch.setattr(auto_index, "_busy_by_hand", lambda: next(calls, True))
    auto_index.run_once()
    assert deep_objects.videos(db) == []
    assert _waiting(folder, db) == [video]


def test_an_unreadable_video_is_tried_once(setup):
    folder, db, _ = setup
    (folder / "broken.mp4").write_bytes(b"not a video")
    auto_index.run_once()
    assert _waiting(folder, db) == []


def test_switched_off_does_nothing_and_on_again_starts_from_now(setup):
    folder, db, saved = setup
    _video(folder / "a.mp4")
    auto_index.set_enabled(False)
    auto_index.run_once()
    assert deep_objects.videos(db) == []
    auto_index.set_enabled(True)
    assert saved["since"] > time.time() - 5
    auto_index.run_once()
    assert deep_objects.videos(db) == []


def test_environment_variable_decides(setup, monkeypatch):
    _, _, saved = setup
    saved["enabled"] = False
    monkeypatch.setenv("SVCS_AUTO_INDEX", "1")
    assert auto_index.enabled()
    monkeypatch.setenv("SVCS_AUTO_INDEX", "0")
    saved["enabled"] = True
    assert not auto_index.enabled()


def test_the_switch_route(setup, monkeypatch):
    _, _, saved = setup
    with _state_lock:
        _status.setdefault("config", {})
    client = app.test_client()
    assert client.post("/api/deep_search/auto", json={"enabled": "yes"}).status_code == 400
    assert client.post("/api/deep_search/auto", json={"enabled": False}).status_code == 200
    assert saved["enabled"] is False
    assert client.get("/api/deep_search/status").get_json()["auto"]["enabled"] is False
    monkeypatch.setenv("SVCS_AUTO_INDEX", "1")
    assert client.post("/api/deep_search/auto", json={"enabled": False}).status_code == 409
