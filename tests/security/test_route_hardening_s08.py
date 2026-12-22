"""
tests/security/test_route_hardening_s08.py

Pins the fixes for Phase 1 audit findings in the S08 routes: S08-050 (status
leaked the encryption password and RTSP password), S08-070 (config export
wrote the RTSP password), S08-060 and S08-061 (plate, benchmark and content
detection routes read any path on the host, uncapped and unserialized).

Author: Bloodawn (KheivenD), 2026-12-19 (cleanup phase 2, security pass).
"""

import sys
import threading
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import surveillance.server.app as gui_module  # noqa: E402
import surveillance.server.routes.plates_bp as plates_bp  # noqa: E402
import surveillance.server.routes.presets_bp as presets_bp  # noqa: E402

RTSP = "rtsp://admin:hunter2secret@192.168.1.50/stream1"


@pytest.fixture()
def client():
    gui_module.app.config["TESTING"] = True
    return gui_module.app.test_client()


@pytest.fixture()
def leaky_status(monkeypatch):
    cfg = {"input_source": RTSP, "encrypt_password": "my-vault-pass", "camera_id": "cam_00"}
    monkeypatch.setitem(gui_module._status, "config", dict(cfg))
    monkeypatch.setitem(gui_module._status, "last_config", dict(cfg))
    return cfg


def test_status_never_returns_the_encryption_or_camera_password(client, leaky_status):
    body = client.get("/api/status").get_data(as_text=True)
    assert "my-vault-pass" not in body
    assert "hunter2secret" not in body
    data = client.get("/api/status").get_json()
    assert data["config"]["encrypt_password_set"] is True
    assert data["last_config"]["encrypt_password_set"] is True
    assert "192.168.1.50" in data["config"]["input_source"]


def test_status_scrubbing_does_not_touch_the_running_config(client, leaky_status):
    client.get("/api/status")
    assert gui_module._status["config"]["encrypt_password"] == "my-vault-pass"
    assert gui_module._status["config"]["input_source"] == RTSP


def test_config_export_does_not_write_the_camera_password(client, leaky_status):
    r = client.get("/api/config/export")
    assert r.status_code == 200
    text = r.get_data(as_text=True)
    assert "hunter2secret" not in text and "my-vault-pass" not in text
    assert "192.168.1.50" in text


@pytest.fixture()
def roots(tmp_path, monkeypatch):
    allowed = tmp_path / "media"
    allowed.mkdir()
    for mod in (plates_bp, presets_bp):
        monkeypatch.setattr(mod, "allowed_media_roots", lambda: [allowed])
    outside = tmp_path / "private" / "clip.mp4"
    outside.parent.mkdir()
    outside.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    return allowed, outside


@pytest.mark.parametrize("route,body", [
    ("/api/enhance/plates", {}),
    ("/api/enhance/benchmark", {"roi_box": [0, 0, 10, 10]}),
])
def test_plate_routes_refuse_files_outside_the_media_folders(client, roots, route, body):
    _allowed, outside = roots
    r = client.post(route, json={"file_path": str(outside), **body})
    missing = client.post(route, json={"file_path": str(outside.with_name("gone.mp4")), **body})
    assert r.status_code == missing.status_code == 404
    assert r.get_json() == {"error": f"No such video in your media folders: {outside}"}


def test_content_detection_refuses_files_outside_the_media_folders(client, roots):
    _allowed, outside = roots
    r = client.post("/api/detect_content", json={"path": str(outside)})
    assert r.status_code == 400
    assert "media folders" in r.get_json()["error"]


def test_benchmark_rejects_an_unsupported_scale(client, roots):
    allowed, _ = roots
    clip = allowed / "a.mp4"
    clip.write_bytes(b"x")
    r = client.post("/api/enhance/benchmark",
                    json={"file_path": str(clip), "roi_box": [0, 0, 10, 10], "sr_scale": 64})
    assert r.status_code == 400


def test_plate_reader_caps_frames_and_runs_one_job_at_a_time(client, roots, monkeypatch):
    allowed, _ = roots
    clip = allowed / "a.mp4"
    clip.write_bytes(b"x")
    seen, gate, entered = {}, threading.Event(), threading.Event()

    class FakeResult:
        def to_dict(self):
            return {"ok": True}

    class FakeReader:
        def __init__(self, **k):
            pass

        def read_plates_from_video(self, src, **k):
            seen.update(k)
            entered.set()
            gate.wait(5)
            return FakeResult()

    monkeypatch.setattr(plates_bp, "_import_plate_reader", lambda: FakeReader)
    first = {}
    t = threading.Thread(target=lambda: first.setdefault(
        "r", gui_module.app.test_client().post(
            "/api/enhance/plates", json={"file_path": str(clip), "max_frames": 10**9})))
    t.start()
    assert entered.wait(5)
    busy = client.post("/api/enhance/plates", json={"file_path": str(clip)})
    gate.set()
    t.join(5)
    assert busy.status_code == 429
    assert first["r"].status_code == 200
    assert seen["max_frames"] == 300


def test_status_checks_never_hold_the_job_slot(client, roots, monkeypatch):
    allowed, _ = roots
    clip = allowed / "a.mp4"
    clip.write_bytes(b"x")

    class FakeResult:
        def to_dict(self):
            return {"ok": True}

    class FakeReader:
        def __init__(self, **k):
            pass

        def status(self):
            return {"ocr_backend": "none"}

        def read_plates_from_video(self, src, **k):
            return FakeResult()

    monkeypatch.setattr(plates_bp, "_import_plate_reader", lambda: FakeReader)
    for _ in range(3):
        assert client.get("/api/enhance/plates/status").status_code == 200
    assert client.post("/api/enhance/plates", json={"file_path": str(clip)}).status_code == 200
