"""
Known vehicles by plate, end to end with real FFmpeg decoding. The detector and
the plate reader are stand-ins: one "car" per frame, and the plate is decided
by the clip's colour.
"""
import shutil
import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

from surveillance.server.app import app as flask_app
from surveillance.server.services import known_vehicles
from surveillance.storage.db import initialize_database, insert_segment, plates
from surveillance.storage.db.schema import get_connection

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


class CarEverywhere:
    def infer(self, frame):
        return [SimpleNamespace(class_name="car", xyxy=(20, 20, 200, 160))]


class ColourReader:
    """Red cars carry ABC1234, blue ones XYZ9876, green ones a single bad read."""

    def __init__(self):
        self.green_reads = 0

    def read_images(self, images):
        return [self._read(image.reshape(-1, 3).mean(axis=0)) for image in images]

    def _read(self, bgr):
        colour = int(np.argmax(bgr))
        if colour == 2:
            return [("ABC1234", 0.95)]
        if colour == 0:
            return [("XYZ9876", 0.95)]
        self.green_reads += 1
        return [("QQQ1111", 0.95)] if self.green_reads == 1 else []


def _clip(db, folder, name, colour, camera, when):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={colour}:s=320x180:d=3:r=5",
                    "-pix_fmt", "yuv420p", str(folder / f"{name}.mp4")], check=True)
    insert_segment(timestamp=when, camera_id=camera, target_detected=True, roi_count=1,
                   file_size=1, duration=3.0, file_path=f"{name}.mp4", db_path=db)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(known_vehicles, "resolve_clip", lambda db_path, name: tmp_path / name)
    path = tmp_path / "metadata.db"
    initialize_database(path)
    plates.ensure_tables(path)
    return path


def _scan(db):
    known_vehicles.scan_pending(db, ColourReader(), CarEverywhere())
    return plates.sightings(db)


@needs_ffmpeg
def test_known_and_unknown_vehicles_are_told_apart(db, tmp_path):
    plates.add_known(db, "abc-1234", "Mum's car")
    _clip(db, tmp_path, "a", "red", "gate", "20261201T080000Z")
    _clip(db, tmp_path, "b", "blue", "gate", "20261201T090000Z")
    seen = {s["plate"]: s for s in _scan(db)}
    assert (seen["ABC1234"]["status"], seen["ABC1234"]["name"]) == ("known", "Mum's car")
    assert seen["XYZ9876"]["status"] == "unknown"


@needs_ffmpeg
def test_a_known_vehicle_on_another_camera_is_pointed_out(db, tmp_path):
    plates.add_known(db, "ABC1234", "van")
    _clip(db, tmp_path, "a", "red", "gate", "20261201T080000Z")
    _clip(db, tmp_path, "b", "red", "yard", "20261202T080000Z")
    _clip(db, tmp_path, "c", "red", "gate", "20261203T080000Z")
    assert [(s["camera_id"], s["status"]) for s in _scan(db)] == [
        ("gate", "known"), ("yard", "new camera"), ("gate", "known")]


@needs_ffmpeg
def test_one_lone_read_is_not_a_sighting(db, tmp_path):
    _clip(db, tmp_path, "a", "green", "gate", "20261201T080000Z")
    assert _scan(db) == []
    assert plates.pending(db) == []


@needs_ffmpeg
def test_hidden_clips_drop_out_and_removed_plates_read_as_unknown(db, tmp_path):
    plates.add_known(db, "ABC1234", "van")
    _clip(db, tmp_path, "a", "red", "gate", "20261201T080000Z")
    _scan(db)
    plates.remove_known(db, "ABC1234")
    assert plates.sightings(db)[0]["status"] == "unknown"
    with get_connection(db) as conn:
        conn.execute("UPDATE segments SET hidden = 1")
    assert plates.sightings(db) == []


def test_letter_o_and_zero_are_the_same_plate(db):
    plates.add_known(db, "BOB1", "one")
    plates.add_known(db, "B0B1", "two")
    assert [(k["plate"], k["name"]) for k in plates.known(db)] == [("B0B1", "two")]


@pytest.mark.parametrize("text", ["", "ab", "A" * 12, "!!!"])
def test_text_that_cannot_be_a_plate_is_refused(db, text):
    with pytest.raises(ValueError):
        plates.add_known(db, text, "x")


def test_routes_add_list_and_remove(db, monkeypatch):
    from surveillance.server.routes import known_vehicles_bp
    monkeypatch.setattr(known_vehicles_bp, "_archive_db", lambda: db)
    monkeypatch.setattr(known_vehicles, "reader_ready", lambda: False)
    client = flask_app.test_client()
    assert client.post("/api/vehicles/known", json={"plate": "?"}).status_code == 400
    assert client.post("/api/vehicles/known", json={"plate": "ABC1234", "name": "van"}).status_code == 200
    data = client.get("/api/vehicles").get_json()
    assert [k["name"] for k in data["known"]] == ["van"] and data["reader_ready"] is False
    assert client.post("/api/vehicles/scan").status_code == 409
    assert client.delete("/api/vehicles/known/ABC1234").status_code == 200
    assert client.get("/api/vehicles").get_json()["known"] == []
