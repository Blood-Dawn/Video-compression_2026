"""Labeling: starting boxes from a scan, fixing them, and exporting them."""
import subprocess
import zipfile
from xml.etree import ElementTree

import pytest

from surveillance.crypto.encryption import decrypt_file
from surveillance.engine.labeling import export, tracks
from surveillance.media.ffmpeg import ffmpeg_path
from surveillance.server.app import app
from surveillance.server.services import deep_search, labeling
from tests.server.test_deep_search import FakeDetector, FakeModel

VIDEO = {"name": "a.mp4", "width": 100, "height": 100, "fps": 10.0, "frames": 20}


def _car(*keys):
    return tracks.clean([{"label": "car", "keys": list(keys)}])


def test_a_box_slides_between_keys_and_stops_where_it_is_marked_gone():
    keys = _car([0, 0.0, 0.1, 0.2, 0.2, 0], [1, 0.4, 0.1, 0.2, 0.2, 0], [1.5, 0.4, 0.1, 0.2, 0.2, 1])[0]["keys"]
    assert tracks.box_at(keys, 0.5) == pytest.approx([0.2, 0.1, 0.2, 0.2])
    assert tracks.box_at(keys, 1.4) == [0.4, 0.1, 0.2, 0.2]
    assert tracks.box_at(keys, 1.5) is None


@pytest.mark.parametrize("bad", [
    "nope", [{"label": "car"}], [{"keys": [[0, 1, 2]]}], [{"keys": [[0, float("nan"), 0, 1, 1, 0]]}],
    [{"keys": [[0, None, 0, 1, 1, 0]]}],
])
def test_labels_that_cannot_be_used_are_refused(bad):
    with pytest.raises(ValueError):
        tracks.clean(bad)


def test_cvat_export_lists_every_frame_and_the_end_of_the_track():
    car = _car([0.2, 0.1, 0.1, 0.2, 0.2, 0], [0.5, 0.4, 0.1, 0.2, 0.2, 0], [0.7, 0.4, 0.1, 0.2, 0.2, 1])
    root = ElementTree.fromstring(export.cvat_xml(car, VIDEO))
    boxes = root.findall("track/box")
    assert [int(b.get("frame")) for b in boxes] == [2, 3, 4, 5, 6, 7]
    assert [b.get("keyframe") for b in boxes] == ["1", "0", "0", "1", "0", "1"]
    assert [b.get("outside") for b in boxes] == ["0"] * 5 + ["1"]
    assert (boxes[0].get("xtl"), boxes[3].get("xtl")) == ("10.00", "40.00")
    assert root.find("meta/task/original_size/width").text == "100"


def test_a_scan_seeds_tracks_and_a_long_gap_ends_one():
    made = tracks.from_scan("car", [[0.0, 0.1, 0.1, 0.2, 0.2], [10.0, 0.5, 0.1, 0.2, 0.2]], 0.5, 30.0)
    assert [(k[0], k[5]) for k in made["keys"]] == [(0.0, 0), (0.5, 1), (10.0, 0), (10.5, 1)]


@pytest.fixture
def clip(tmp_path, monkeypatch):
    monkeypatch.setattr(deep_search, "allowed_media_roots", lambda: [tmp_path.resolve()])
    video = tmp_path / "yard.mp4"
    subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=2:r=10",
                    "-pix_fmt", "yuv420p", str(video)], check=True, timeout=60)
    return tmp_path / "metadata.db", video.resolve(), tmp_path


def test_a_scanned_video_starts_with_its_boxes_and_saved_work_wins(clip):
    db, video, _ = clip
    assert labeling.load(db, video)["tracks"] == []
    deep_search.scan_video(db, video, FakeModel(), FakeDetector())
    found = labeling.load(db, video)["tracks"]
    assert sorted(t["label"] for t in found) == ["car", "person"]
    assert len(found[0]["keys"]) >= 3
    labeling.save(db, video, found[:1])
    assert len(labeling.load(db, video)["tracks"]) == 1
    deep_search.scan_video(db, video, FakeModel(), FakeDetector())     # keeps the hand work
    assert len(labeling.load(db, video)["tracks"]) == 1
    assert len(labeling.load(db, video, fresh=True)["tracks"]) == 2


def test_frames_are_cut_for_any_time(clip):
    _, video, _ = clip
    first = labeling.frame_jpeg(video, 0.0)
    assert first.startswith(b"\xff\xd8") and labeling.frame_jpeg(video, 99.0) != first


def test_export_zips_the_labels_and_encrypts_when_asked(clip):
    db, video, out = clip
    with pytest.raises(ValueError, match="no labels"):
        labeling.export_bundle(db, video, out, False)
    labeling.save(db, video, [{"label": "car", "keys": [[0, 0.1, 0.1, 0.2, 0.2, 0]]}])
    plain = labeling.export_bundle(db, video, out, True)
    with zipfile.ZipFile(plain) as bundle:
        assert sorted(bundle.namelist()) == ["annotations.coco.json", "annotations.xml", "yard.mp4"]
    with pytest.raises(ValueError, match="at least"):
        labeling.export_bundle(db, video, out, False, "short")
    locked = labeling.export_bundle(db, video, out, False, "correct horse")
    assert locked.name.endswith(".zip.enc") and not list(locked.parent.glob("*.part"))
    opened = decrypt_file(locked, password="correct horse", output_path=out / "opened.zip")
    assert zipfile.is_zipfile(opened)
    assert video.is_file()


def test_the_routes_refuse_a_video_outside_the_media_folders(clip):
    _, _, out = clip
    client = app.test_client()
    assert client.get("/api/labels?path=/etc/passwd").status_code == 400
    assert client.get("/api/labels/frame?path=" + str(out / "missing.mp4")).status_code == 400
