"""
tests/security/test_route_hardening_s07.py

Pins the fixes for the Phase 1 audit findings in the S07 routes
(svcs_cleanup BUG_LIST: S07-001, S07-002, S07-003, S07-013, S07-028, S07-029,
S07-031, S07-032, S07-035). Each test fails on the pre-fix code.

Author: Bloodawn (KheivenD), 2026-12-18 (cleanup phase 2, security pass).
"""

import io
import os
import stat
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import surveillance.server.app as gui_module  # noqa: E402
import surveillance.server.routes.encryption_bp as eb  # noqa: E402
import surveillance.server.routes.events_bp as events_bp  # noqa: E402
import surveillance.server.routes.files_bp as files_bp  # noqa: E402
import surveillance.server.routes.hls_bp as hls_bp  # noqa: E402
import surveillance.server.services.hls_runner as hls_runner  # noqa: E402
import surveillance.server.security.path_safety as ps  # noqa: E402


@pytest.fixture()
def client():
    gui_module.app.config["TESTING"] = True
    return gui_module.app.test_client()


# ── /api/keygen (S07-001 critical, S07-013) ──────────────────────────────────


@pytest.fixture()
def keygen(tmp_path, monkeypatch, client):
    if not eb._CRYPTO_AVAILABLE:
        pytest.skip("cryptography not installed")
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setitem(gui_module._status, "config", {"output_dir": str(out)})
    return SimpleNamespace(out=out, client=client)


def test_keygen_refuses_to_replace_an_existing_key_by_default(keygen):
    first = keygen.client.post("/api/keygen", json={})
    assert first.status_code == 200
    key_path = keygen.out / "camera.key"
    original = key_path.read_bytes()

    again = keygen.client.post("/api/keygen", json={})
    assert again.status_code == 409
    body = again.get_json()
    assert body["exists"] is True
    assert Path(body["path"]) == key_path.resolve()
    assert key_path.read_bytes() == original


@pytest.mark.parametrize("flag", ["true", 1, "yes", None])
def test_keygen_overwrite_needs_the_json_boolean_true(keygen, flag):
    keygen.client.post("/api/keygen", json={})
    original = (keygen.out / "camera.key").read_bytes()
    r = keygen.client.post("/api/keygen", json={"overwrite": flag})
    assert r.status_code == 409
    assert (keygen.out / "camera.key").read_bytes() == original


def test_confirmed_overwrite_keeps_the_old_key_as_a_backup(keygen):
    keygen.client.post("/api/keygen", json={})
    key_path = keygen.out / "camera.key"
    original = key_path.read_bytes()

    r = keygen.client.post("/api/keygen", json={"overwrite": True})
    assert r.status_code == 200
    backup = Path(r.get_json()["backup"])
    assert backup.parent == key_path.parent.resolve()
    assert backup.name.startswith("camera.key.replaced-")
    assert backup.read_bytes() == original
    assert len(key_path.read_bytes()) == 32
    assert key_path.read_bytes() != original


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_new_key_file_is_owner_only_from_creation(keygen):
    old = os.umask(0)
    try:
        r = keygen.client.post("/api/keygen", json={"filename": "fresh.key"})
    finally:
        os.umask(old)
    mode = stat.S_IMODE((keygen.out / "fresh.key").stat().st_mode)
    assert r.status_code == 200 and mode == 0o600


def test_dashboard_asks_before_replacing_a_key():
    js = (SRC / "surveillance" / "server" / "web" / "static" / "js" / "pipeline.js").read_text(encoding="utf-8")
    body = js[js.index("async function generateKeyFile"):]
    body = body[:body.index("\n}\n")]
    assert "window.confirm(" in body
    assert "res.status === 409" in body
    # The first request never asks for an overwrite.
    assert "post(false)" in body and body.index("post(false)") < body.index("post(true)")


# ── /api/hls/start (S07-002, S07-003) ─────────────────────────────────────────


@pytest.fixture()
def hls(tmp_path, monkeypatch, client):
    media = tmp_path / "media"
    media.mkdir()
    started = []
    monkeypatch.setattr(hls_bp, "allowed_media_roots", lambda: [media])
    monkeypatch.setattr(hls_bp, "_default_output_dir", lambda: str(media))
    monkeypatch.setattr(hls_bp, "_hls_annotator_thread", lambda *a: started.append(a))
    fake_log = mock.Mock()
    monkeypatch.setattr(hls_bp, "log", fake_log)
    monkeypatch.setattr(hls_runner, "_hls_stop_event", None)
    monkeypatch.setattr(hls_runner, "_hls_thread", None)
    with hls_bp._hls_lock:
        hls_bp._hls_state["running"] = False
    yield SimpleNamespace(media=media, client=client, started=started, log=fake_log,
                          tmp=tmp_path)
    with hls_bp._hls_lock:
        hls_bp._hls_state.update(running=False, camera_id=None, input_source=None)


@pytest.mark.parametrize("camera_id", ["..", "../..", "a/b", "a\\b", "x" * 65, "cam 1"])
def test_hls_start_rejects_a_camera_id_that_is_not_a_plain_name(hls, camera_id):
    victim = hls.media / "hls" / "keep.ts"
    victim.parent.mkdir()
    victim.write_bytes(b"recording")
    r = hls.client.post("/api/hls/start", json={"input_source": "0", "camera_id": camera_id})
    assert r.status_code == 400
    assert victim.exists() and hls.started == []


def test_hls_start_refuses_an_output_dir_outside_the_media_folders(hls):
    outside = hls.tmp / "elsewhere"
    target = outside / "hls" / "cam_00"
    target.mkdir(parents=True)
    precious = target / "keep.ts"
    precious.write_bytes(b"recording")
    r = hls.client.post("/api/hls/start", json={
        "input_source": "0", "camera_id": "cam_00", "output_dir": str(outside)})
    assert r.status_code == 400
    assert precious.exists() and hls.started == []


def test_hls_start_still_works_inside_the_media_folders(hls):
    r = hls.client.post("/api/hls/start", json={"input_source": "0", "camera_id": "cam_00"})
    assert r.status_code == 200
    assert (hls.media / "hls" / "cam_00").is_dir()


def test_hls_start_never_logs_the_camera_password(hls):
    r = hls.client.post("/api/hls/start", json={
        "input_source": "rtsp://admin:hunter2secret@192.168.1.50/stream1",
        "camera_id": "cam_00"})
    assert r.status_code == 200
    logged = repr(hls.log.mock_calls)
    assert "192.168.1.50" in logged
    assert "hunter2secret" not in logged


def test_hls_runner_error_messages_drop_the_camera_password(monkeypatch):
    """_open_capture's error ends up in /api/hls/status and the log stream."""
    fake_cap = mock.Mock()
    fake_cap.isOpened.return_value = False
    monkeypatch.setattr(hls_runner.cv2, "VideoCapture", lambda *a, **k: fake_cap)
    monkeypatch.setattr(hls_runner, "log", mock.Mock())
    _cap, err = hls_runner._open_capture("http://admin:hunter2secret@192.168.1.50/cam.mjpg")
    assert err and "hunter2secret" not in err


# ── /api/events/recent (S07-028) ─────────────────────────────────────────────


def test_events_recent_caps_the_limit(monkeypatch, client, tmp_path):
    seen = {}

    def fake_read_recent(out, limit):
        seen["limit"] = limit
        return []

    monkeypatch.setattr(events_bp, "_default_output_dir", lambda: tmp_path)
    monkeypatch.setattr(events_bp.event_log, "read_recent", fake_read_recent)
    client.get("/api/events/recent?limit=100000000")
    assert seen["limit"] == 1000


# ── /api/media and /media (S07-029, S07-032) ─────────────────────────────────


@pytest.fixture()
def media_roots(tmp_path, monkeypatch):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    monkeypatch.setattr(ps, "allowed_media_roots", lambda: [allowed])
    return allowed


def test_api_media_gives_the_same_answer_for_existing_and_missing_outside_paths(
        client, media_roots, tmp_path):
    real = tmp_path / "outside" / "exists.mp4"
    real.parent.mkdir()
    real.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    missing = tmp_path / "outside" / "missing.mp4"
    a = client.get("/api/media", query_string={"path": str(real)}).status_code
    b = client.get("/api/media", query_string={"path": str(missing)}).status_code
    c = client.get("/api/media", query_string={"path": str(tmp_path / "x" / "passwd")}).status_code
    assert a == b == c == 403


def test_media_route_does_not_serve_repo_files_outside_the_media_folders(
        client, media_roots, monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs" / "shot.png").write_bytes(b"\x89PNG")
    monkeypatch.setattr(files_bp, "_ROOT", repo)
    assert client.get("/media/docs/shot.png").status_code == 404


# ── /api/upload (S07-031) ────────────────────────────────────────────────────


def test_two_uploads_with_one_name_never_share_a_file(tmp_path, monkeypatch):
    from werkzeug.datastructures import FileStorage

    up = tmp_path / "uploads"
    up.mkdir()
    monkeypatch.setattr(files_bp, "_upload_dir", lambda: up)
    # Both requests reach the save step before either writes, which is the
    # window where the old exists()-then-save code picked the same name.
    barrier = threading.Barrier(2)
    real_save = FileStorage.save

    def slow_save(self, dst, *a, **k):
        barrier.wait(timeout=5)
        return real_save(self, dst, *a, **k)

    monkeypatch.setattr(FileStorage, "save", slow_save)
    results = []

    def go(payload):
        c = gui_module.app.test_client()
        r = c.post("/api/upload", data={"file": (io.BytesIO(payload), "same.mp4")},
                   content_type="multipart/form-data")
        results.append(r.get_json()["path"])

    threads = [threading.Thread(target=go, args=(b"A" * 100,)),
               threading.Thread(target=go, args=(b"B" * 100,))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(set(results)) == 2
    assert sorted(Path(p).read_bytes()[:1] for p in results) == [b"A", b"B"]


# ── /api/browse (S07-035) ────────────────────────────────────────────────────


def test_browse_refuses_a_remote_client(client, monkeypatch):
    import surveillance.server.native_dialog as nd
    called = []
    monkeypatch.setattr(nd, "pick_file", lambda *a, **k: called.append(a) or "X")
    r = client.get("/api/browse", environ_base={"REMOTE_ADDR": "192.168.1.20"})
    assert r.status_code == 403 and called == []
    ok = client.get("/api/browse", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert ok.status_code == 200 and called
