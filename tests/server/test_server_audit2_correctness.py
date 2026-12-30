"""
tests/server/test_server_audit2_correctness.py

Audit 2 server correctness fixes: persisted settings survive a run, state files
are written atomically, config import leaves the running job alone, the
updater cannot be double-started or stuck verifying, retention defaults to the
non-destructive policy, and the other fixes grouped below.
"""

import hashlib
import json
import sys
import threading
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.server import app as app_module  # noqa: E402
from surveillance.server.services import (  # noqa: E402
    atomic_io, gui_state_persist, job_history, pipeline_runner, retention,
    update_manager as um,
)
from surveillance.server.state import _state_lock, _status  # noqa: E402
from surveillance.server.services import upload_storage as upload_storage_mod


@pytest.fixture()
def saved_status():
    with _state_lock:
        old = {k: _status.get(k) for k in ("config", "last_config", "imported_config",
                                           "setup_complete", "running")}
        _status["config"] = {}
    yield
    with _state_lock:
        for k, v in old.items():
            if v is None:
                _status.pop(k, None)
            else:
                _status[k] = v


# -- A07-002: a run must not wipe the persisted settings ----------------------

def test_starting_a_run_keeps_persisted_settings(saved_status, tmp_path, monkeypatch):
    state_file = tmp_path / "gui_state.json"
    monkeypatch.setattr(gui_state_persist, "_GUI_STATE_FILE", state_file)
    monkeypatch.setattr(pipeline_runner, "run_pipeline", lambda **kw: None)
    monkeypatch.setattr(pipeline_runner, "_start_cpu_sampler", lambda *a, **k: None)
    monkeypatch.setattr(pipeline_runner, "_stop_cpu_sampler", lambda *a, **k: None)
    with _state_lock:
        _status["config"] = {"output_dir": "/o", "encrypted_dir": "/enc", "library_folder": "/lib",
                             "autocompress": {"folder": "/w"}, "retention": {"enabled": True}}
    config = {"input_source": "0", "output_dir": "/o", "mode": "mode0", "camera_id": "c",
              "job_id": "j1"}
    pipeline_runner._run_pipeline_thread(config, threading.Event())
    with _state_lock:
        cfg = dict(_status["config"])
    assert cfg["encrypted_dir"] == "/enc" and cfg["library_folder"] == "/lib"
    assert cfg["retention"] == {"enabled": True} and cfg["autocompress"] == {"folder": "/w"}
    assert cfg["job_id"] == "j1"
    saved = json.loads(state_file.read_text())
    assert saved["retention"] == {"enabled": True} and saved["encrypted_dir"] == "/enc"


# -- A09-007, A10-010: atomic state files -------------------------------------

def test_atomic_write_keeps_the_old_file_when_the_write_fails(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    target.write_text("old")

    def fail(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(atomic_io.os, "replace", fail)
    with pytest.raises(OSError):
        atomic_io.write_text_atomic(target, "new")
    assert target.read_text() == "old"
    assert list(tmp_path.glob("*.tmp")) == []


def test_job_history_write_is_atomic(tmp_path, monkeypatch):
    f = tmp_path / "jobs.json"
    monkeypatch.setattr(job_history, "_jobs_file", lambda: f)
    first = job_history.record_job(kind="compress", label="a", status="completed")
    assert first is not None
    monkeypatch.setattr(atomic_io.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("x")))
    job_history.record_job(kind="compress", label="b", status="completed")
    assert [j["label"] for j in json.loads(f.read_text())] == ["a"]


def test_concurrent_gui_state_saves_end_with_the_latest_values(saved_status, tmp_path, monkeypatch):
    monkeypatch.setattr(gui_state_persist, "_GUI_STATE_FILE", tmp_path / "gui_state.json")
    errors = []

    def worker(i):
        try:
            for n in range(20):
                with _state_lock:
                    _status["config"]["output_dir"] = f"/o{i}-{n}"
                gui_state_persist._save_gui_state()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    final = json.loads((tmp_path / "gui_state.json").read_text())
    with _state_lock:
        assert final["output_dir"] == _status["config"]["output_dir"]


# -- A08-002: loading saved state is not an import side effect -----------------

def test_saved_state_is_loaded_by_create_app_not_at_import(saved_status, tmp_path, monkeypatch):
    from surveillance.server.routes import queries_bp
    assert not hasattr(queries_bp, "_load_gui_state")
    state_file = tmp_path / "gui_state.json"
    state_file.write_text(json.dumps({"output_dir": "/saved/out", "setup_complete": True}))
    monkeypatch.setattr(gui_state_persist, "_GUI_STATE_FILE", state_file)
    monkeypatch.setattr(app_module, "start_hw_sampler", lambda: None)
    assert "output_dir" not in _status["config"]
    app_module.create_app()
    assert _status["config"]["output_dir"] == "/saved/out"


# -- A08-005: config import must not touch the running job's config ------------

def test_config_import_leaves_last_config_alone(saved_status):
    client = app_module.app.test_client()
    with _state_lock:
        _status["last_config"] = {"input_source": "rtsp://cam/stream", "mode": "mode0"}
    resp = client.post("/api/config/import", json={"svcs_config_version": "1.0",
                                                   "input_source": "0", "mode": "mode1"})
    assert resp.status_code == 200
    with _state_lock:
        assert _status["last_config"]["input_source"] == "rtsp://cam/stream"
        assert _status["imported_config"]["mode"] == "mode1"


def test_export_falls_back_to_the_imported_config(saved_status):
    client = app_module.app.test_client()
    with _state_lock:
        _status["last_config"] = None
    client.post("/api/config/import", json={"svcs_config_version": "1.0", "mode": "mode1"})
    exported = json.loads(client.get("/api/config/export").get_data(as_text=True))
    assert exported["mode"] == "mode1"


# -- A10-009: a partial retention policy is not destructive --------------------

def test_partial_retention_policy_deletes_nothing_by_size(tmp_path):
    from surveillance.storage import compressed_index as cidx
    comp = cidx.compressed_subdir(tmp_path / "out")
    clip = comp / "a.mp4"
    clip.write_bytes(b"x" * 1000)
    old = clip.stat().st_mtime - 10 * 86400
    import os
    os.utime(clip, (old, old))
    summary = retention.purge_once(str(tmp_path / "out"),
                                   {"enabled": True, "max_total_gb": 1e-9})
    assert clip.exists() and summary.get("by_size", 0) == 0


# -- A10-002, A10-003: updater ------------------------------------------------

@pytest.fixture()
def fresh_updater():
    um.reset()
    yield
    um.reset()


def test_a_verify_read_error_ends_in_error_not_stuck_verifying(fresh_updater, tmp_path, monkeypatch):
    name = "SVCS-Setup-9.exe"
    monkeypatch.setattr(um, "_staging_dir", lambda: tmp_path)

    class _Resp:
        headers = {"Content-Length": "3"}

        def __init__(self, body):
            self._b = body

        def read(self, n=-1):
            b, self._b = self._b, b""
            return b

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(um.urllib.request, "urlopen",
                        lambda req, timeout=30: _Resp(b"abc" if str(getattr(req, "full_url", req)).endswith(".exe")
                                                      else f"{'0' * 64}  {name}\n".encode()))
    monkeypatch.setattr(um, "_sha256_file", lambda p: (_ for _ in ()).throw(PermissionError("locked")))
    base = "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v9/"
    um._download_and_verify({"latest_version": "v9", "download_url": base + name,
                             "checksum_url": base + "SHA256SUMS.txt"})
    assert um.get_status()["phase"] == "error"


def test_an_incomplete_read_is_not_raised_from_the_release_fetch(monkeypatch):
    def boom(req, timeout=5):
        raise um.http.client.IncompleteRead(b"")
    monkeypatch.setattr(um.urllib.request, "urlopen", boom)
    assert um._fetch_releases() is None
    assert um._fetch_checksum("https://github.com/x/y/releases/download/v/SHA256SUMS.txt", "a.exe") is None


def test_two_download_clicks_start_one_worker(fresh_updater, monkeypatch):
    started = []
    gate = threading.Event()

    def slow_check():
        gate.wait(2)
        return {"update_available": True, "download_url": "https://x/a.exe", "latest_version": "v9"}

    monkeypatch.setattr(um, "check_for_update", slow_check)
    monkeypatch.setattr(um, "_download_and_verify", lambda info: started.append(info))
    first = threading.Thread(target=um.start_download)
    first.start()
    while um.get_status()["phase"] != "downloading":
        pass
    um.start_download()
    gate.set()
    first.join(3)
    if um._download_thread is not None:
        um._download_thread.join(3)
    assert len(started) == 1


def test_two_install_requests_launch_one_helper(fresh_updater, tmp_path, monkeypatch):
    installer = tmp_path / "SVCS-Setup.exe"
    installer.write_bytes(b"x")
    um._set(phase="ready", installer_path=str(installer),
            installer_sha256=hashlib.sha256(b"x").hexdigest())
    monkeypatch.setattr(um.sys, "platform", "win32")
    monkeypatch.setattr(um, "_staging_dir", lambda: tmp_path)
    monkeypatch.setattr(um, "_HELPER_STARTUP_CHECK_S", 0.5)
    launched = []
    release = threading.Event()

    class _Helper:
        def wait(self, timeout=None):
            release.wait(2)
            raise um.subprocess.TimeoutExpired("powershell", timeout)

    monkeypatch.setattr(um.subprocess, "Popen", lambda *a, **k: launched.append(1) or _Helper())
    first = threading.Thread(target=um.install_and_restart)
    first.start()
    while not launched:
        pass
    second = um.install_and_restart()
    release.set()
    first.join(3)
    assert second["ok"] is False and len(launched) == 1


# ============================================================================
# Group B: services and routes
# ============================================================================

# -- A09-002: a clip that fails to compress is not retried every poll ---------

def test_failed_clip_is_not_retried_and_its_partial_output_is_removed(tmp_path, monkeypatch):
    from surveillance.server.services import autocompress_runner as ac
    from surveillance.storage import compressed_index as cidx
    watch = tmp_path / "watch"
    watch.mkdir()
    clip = watch / "bad.mp4"
    clip.write_bytes(b"x" * 64)
    out = tmp_path / "out"
    calls = []

    def boom(**kw):
        calls.append(1)
        partial = Path(kw["output_dir"]) / f"{ac.wf._build_camera_id(clip, 'auto')}_seg0.mp4"
        partial.write_bytes(b"half")
        raise RuntimeError("corrupt")

    monkeypatch.setattr(ac, "run_pipeline", boom)
    monkeypatch.setattr(ac, "_record_batch_job", lambda *a, **k: None)
    ac._failed.clear()
    for _ in range(3):
        ac.scan_once(str(watch), str(out), settle_seconds=0, stable_checks=1)
    assert calls == [1]
    assert list(cidx.compressed_subdir(out).glob("*seg0.mp4")) == []
    ac._failed.clear()


def test_two_starts_make_one_daemon(monkeypatch):
    from surveillance.server.services import autocompress_runner as ac
    monkeypatch.setattr(ac, "_persist_config", lambda *a, **k: None)
    release = threading.Event()
    monkeypatch.setattr(ac, "_run_autocompress_thread", lambda cfg, stop: release.wait(5))
    results = []
    barrier = threading.Barrier(4)

    def go():
        barrier.wait()
        results.append(ac.start_autocompress({"folder": "x"}))

    threads = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    try:
        assert results.count(True) == 1
        assert sum(1 for t in threading.enumerate() if t.name == "autocompress") == 1
    finally:
        release.set()
        ac._ac_thread.join(2)


# -- A09-005, A09-006, A10-006, A10-007: labels and hourly counts ---------------

def _make_db(path, rows):
    import sqlite3
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS segments (file_path TEXT, object_classes TEXT,"
                 " person_count INT, vehicle_count INT, timestamp TEXT, hidden INT)")
    for r in rows:
        conn.execute("INSERT INTO segments VALUES (?,?,?,?,?,?)", r)
    conn.commit()
    return conn


def test_labels_read_a_database_in_a_folder_with_special_characters(tmp_path):
    from surveillance.server.services import library_labels as ll
    db = tmp_path / "Cam #1 100%41" / "metadata.db"
    conn = _make_db(db, [("a.mp4", '["person"]', 1, 0, "20260101T000000Z", 0)])
    conn.close()
    assert "a.mp4" in ll._load_db(db)


def test_labels_see_rows_that_are_only_in_the_wal_file(tmp_path):
    from surveillance.server.services import library_labels as ll
    db = tmp_path / "out" / "metadata.db"
    conn = _make_db(db, [("a.mp4", '["person"]', 1, 0, "20260101T000000Z", 0)])
    conn.execute("PRAGMA wal_autocheckpoint=0")
    assert "a.mp4" in ll._load_db(db) and "b.mp4" not in ll._load_db(db)
    conn.execute("INSERT INTO segments VALUES ('b.mp4','[\"car\"]',0,1,'20260101T000100Z',0)")
    conn.commit()
    assert "b.mp4" in ll._load_db(db)
    conn.close()


def test_hourly_counts_read_a_folder_with_special_characters(tmp_path):
    from surveillance.server.services import db_helpers
    db = tmp_path / "a#b%c" / "metadata.db"
    conn = _make_db(db, [("a.mp4", "[]", 1, 0, "20260101T120000Z", 0)])
    conn.close()
    assert db_helpers.hourly_detection_counts(db)["clips"] == 1


# -- A09-009: samplers --------------------------------------------------------

def test_a_failed_demo_stops_its_cpu_sampler(tmp_path, monkeypatch):
    from surveillance.server.services import cpu_sampler, demo_runner
    if not cpu_sampler._PSUTIL_OK:
        pytest.skip("psutil not installed")

    import surveillance.demo.run_demo as run_demo

    def fake_run_all_demos(progress_callback=None, **kw):
        progress_callback("go", {"phase": "pipeline", "mode": "mode0", "done": False,
                                 "mode_dir": str(tmp_path)})
        raise RuntimeError("demo exploded")

    monkeypatch.setattr(run_demo, "run_all_demos", fake_run_all_demos)
    demo_runner._run_demo_thread({"input_path": "x", "output_root": str(tmp_path),
                                  "modes": ["mode0"]})
    assert not [t for t in threading.enumerate() if t.name == "cpu-sampler" and t.is_alive()]


def test_starting_a_sampler_retires_the_previous_one():
    from surveillance.server.services import cpu_sampler
    if not cpu_sampler._PSUTIL_OK:
        pytest.skip("psutil not installed")
    cpu_sampler._start_cpu_sampler("mode_a")
    first = cpu_sampler._cpu_sampler_thread
    cpu_sampler._start_cpu_sampler("mode_b")
    first.join(5)
    assert not first.is_alive()
    cpu_sampler._stop_cpu_sampler()
    assert not [t for t in threading.enumerate() if t.name == "cpu-sampler" and t.is_alive()]


# -- A09-003, A09-004, A09-010, A07-003: HLS ------------------------------------

def test_an_old_hls_thread_cannot_stop_a_newer_stream():
    from surveillance.server.services import hls_runner as hr
    old, new = threading.Event(), threading.Event()
    with hr._hls_lock:
        hr._hls_state.update(running=True, error=None)
    saved = hr._hls_stop_event
    hr._hls_stop_event = new
    try:
        hr._end_slot(old, "old failure")
        with hr._hls_lock:
            assert hr._hls_state["running"] is True and not hr._hls_state["error"]
        hr._end_slot(new)
        with hr._hls_lock:
            assert hr._hls_state["running"] is False
    finally:
        hr._hls_stop_event = saved


def test_hls_command_makes_even_dimensions():
    from surveillance.server.services import hls_runner as hr
    cmd = hr._build_hls_ffmpeg_cmd(853, 480, 25.0, 50, Path("p.m3u8"))
    assert "scale=trunc(iw/2)*2:trunc(ih/2)*2" in cmd


def test_a_resized_frame_is_fitted_to_the_declared_size():
    import numpy as np
    from surveillance.server.services import hls_runner as hr
    frame = np.zeros((100, 200, 3), dtype=np.uint8)
    assert hr._fit_frame(frame, 200, 100) is frame
    assert hr._fit_frame(frame, 320, 240).shape[:2] == (240, 320)


@pytest.mark.parametrize("source,error", [("rtsp://cam/stream", True), ("0", True),
                                          ("/tmp/clip.mp4", False)])
def test_a_live_source_that_stops_is_reported(source, error):
    from surveillance.server.services import hls_runner as hr
    stop = threading.Event()
    with hr._hls_lock:
        hr._hls_state.update(running=True, error=None)
    saved = hr._hls_stop_event
    hr._hls_stop_event = stop
    try:
        hr._note_source_ended(stop, source)
        with hr._hls_lock:
            assert bool(hr._hls_state["error"]) is error
            hr._hls_state.update(running=False, error=None)
    finally:
        hr._hls_stop_event = saved


def test_a_camera_id_with_a_newline_is_refused(tmp_path):
    from surveillance.server.services import hls_runner as hr
    with pytest.raises(ValueError):
        hr._hls_dir_for("cam1\n", str(tmp_path))


# -- A07-004: finish ----------------------------------------------------------

def test_two_finishes_of_one_upload_give_one_file_and_no_500(tmp_path, monkeypatch):
    from surveillance.server.routes import ingest_bp as ing
    monkeypatch.setattr(ing, "_tmp_dir", lambda: tmp_path / "tmp")
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(ing, "_upload_dir", lambda: tmp_path / "uploads")
    (tmp_path / "uploads").mkdir()
    real_verify = []

    def slow_verify(p):
        real_verify.append(1)
        threading.Event().wait(0.3)
        return True

    monkeypatch.setattr(ing, "_verify_video", slow_verify)
    payload = b"video" * 100
    client = app_module.app.test_client()
    uid = client.post("/api/upload/begin", json={"name": "c.mp4", "size": len(payload)}).get_json()["upload_id"]
    client.post(f"/api/upload/chunk?upload_id={uid}&offset=0", data=payload)
    body = {"upload_id": uid, "sha256": hashlib.sha256(payload).hexdigest()}
    codes = []

    def finish():
        codes.append(app_module.app.test_client().post("/api/upload/finish", json=body).status_code)

    threads = [threading.Thread(target=finish) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert codes == [200, 200]
    assert len(real_verify) == 1
    assert len(list((tmp_path / "uploads").glob("*.mp4"))) == 1


# -- A07-012: demo and start slots --------------------------------------------

def test_demo_start_that_cannot_make_a_thread_frees_the_slot(monkeypatch, tmp_path):
    from surveillance.server.routes import demo_bp
    from surveillance.server.state import _demo_lock, _demo_state

    class _NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(demo_bp.threading, "Thread", _NoThread)
    monkeypatch.setattr(demo_bp, "_save_gui_state", lambda: None)
    resp = app_module.app.test_client().post("/api/demo", json={
        "input_path": str(tmp_path / "x.mp4"), "output_root": str(tmp_path)})
    assert resp.status_code == 500
    with _demo_lock:
        assert _demo_state["running"] is False


def test_pipeline_start_that_cannot_make_a_thread_frees_the_slot(monkeypatch, saved_status):
    from surveillance.server.routes import pipeline_bp

    class _NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(pipeline_bp.threading, "Thread", _NoThread)
    monkeypatch.setattr(pipeline_bp._pipeline_runner, "_pipeline_thread", None)
    with _state_lock:
        _status["running"] = False
    resp = app_module.app.test_client().post("/api/start", json={"input_source": "0"})
    assert resp.status_code == 500
    with _state_lock:
        assert _status["running"] is False


# -- A07-011, A07-008, A07-009: media and decrypt -----------------------------

@pytest.fixture()
def media_dir(tmp_path, monkeypatch):
    from surveillance.server.security import path_safety
    monkeypatch.setattr(path_safety, "allowed_media_roots", lambda: [tmp_path])
    return tmp_path


def test_suffix_range_returns_the_last_bytes(media_dir):
    clip = media_dir / "a.mp4"
    clip.write_bytes(b"0123456789")
    client = app_module.app.test_client()
    resp = client.get(f"/api/media?path={clip}", headers={"Range": "bytes=-4"})
    assert resp.status_code == 206 and resp.get_data() == b"6789"
    assert resp.headers["Content-Range"] == "bytes 6-9/10"
    assert client.get(f"/api/media?path={clip}", headers={"Range": "bytes=2-5"}).get_data() == b"2345"
    bad = client.get(f"/api/media?path={clip}", headers={"Range": "bytes=20-30"})
    assert bad.status_code == 416 and bad.headers["Content-Range"] == "bytes */10"


def test_media_name_with_a_percent_sequence_is_served(media_dir):
    from urllib.parse import quote
    clip = media_dir / "a%41.mp4"
    clip.write_bytes(b"data")
    resp = app_module.app.test_client().get("/api/media?path=" + quote(str(clip)))
    assert resp.status_code == 200 and resp.get_data() == b"data"


def test_decrypt_download_name_is_header_safe(tmp_path, monkeypatch):
    from surveillance.crypto import encryption
    from surveillance.server.routes import encryption_bp as eb
    monkeypatch.setattr(eb, "allowed_media_roots", lambda: [tmp_path])
    key = tmp_path / "k.key"
    key.write_bytes(encryption.generate_key())
    plain = tmp_path / "\u4e2d\u6587 ;q.mp4"
    plain.write_bytes(b"plain video bytes")
    enc = tmp_path / (plain.name + ".enc")
    encryption.encrypt_file(plain, key=key.read_bytes(), output_path=enc)
    resp = app_module.app.test_client().post("/api/decrypt", json={"file_path": str(enc),
                                                                   "key_file": str(key)})
    assert resp.status_code == 200
    resp.headers["Content-Disposition"].encode("latin-1")
    assert resp.get_data() == b"plain video bytes"


def test_decrypt_with_both_credentials_is_a_400(tmp_path, monkeypatch):
    from surveillance.server.routes import encryption_bp as eb
    monkeypatch.setattr(eb, "allowed_media_roots", lambda: [tmp_path])
    enc = tmp_path / "a.mp4.enc"
    enc.write_bytes(b"x" * 100)
    resp = app_module.app.test_client().post("/api/decrypt", json={
        "file_path": str(enc), "password": "p", "key_file": str(tmp_path / "k.key")})
    assert resp.status_code == 400


# -- A07-005: thumbnails ------------------------------------------------------

def test_a_thumbnail_timeout_leaves_no_partial_cache_file(tmp_path, monkeypatch):
    import subprocess
    from surveillance.server.routes import library_bp as lib
    video = tmp_path / "a.mp4"
    video.write_bytes(b"x")
    thumb = tmp_path / "thumbs" / "t.jpg"
    thumb.parent.mkdir()

    def hang(cmd, **kw):
        Path(cmd[-1]).write_bytes(b"\xff\xd8partial")
        raise subprocess.TimeoutExpired(cmd, 30)

    monkeypatch.setattr(lib.subprocess, "run", hang)
    assert lib._make_thumb(video, thumb) is False
    assert list(thumb.parent.iterdir()) == []

    def good(cmd, **kw):
        Path(cmd[-1]).write_bytes(b"\xff\xd8full")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(lib.subprocess, "run", good)
    assert lib._make_thumb(video, thumb) is True
    assert thumb.read_bytes() == b"\xff\xd8full" and len(list(thumb.parent.iterdir())) == 1


# -- A08-003: log stream ------------------------------------------------------

def test_every_log_client_sees_every_line():
    from surveillance.server.routes import sse_bp
    from surveillance.server.state import _log_history, _log_lock
    sse_bp._POLL_S = 0.01
    with _log_lock:
        base = _log_history[-1][0] if _log_history else 0
        for i in range(1, 4):
            _log_history.append((base + i, f"line {i}"))
    client = app_module.app.test_client()
    seen = []
    for _ in range(2):
        resp = client.get("/api/logs", headers={"Last-Event-ID": str(base)}, buffered=False)
        it = iter(resp.response)
        got = []
        while len(got) < 3:
            piece = next(it)
            got.append(piece.decode() if isinstance(piece, bytes) else piece)
        seen.append(got)
        resp.close()
    assert seen[0] == seen[1]
    assert [s.split("data: ")[1].strip() for s in seen[0]] == ['"line 1"', '"line 2"', '"line 3"']


# -- A06-008: certificates ----------------------------------------------------

def test_a_mismatched_key_and_certificate_are_regenerated(tmp_path):
    from surveillance.server.security import tls_cert
    other = tmp_path / "other"
    other.mkdir()
    cert, key, fp1 = tls_cert.ensure_cert(tmp_path)
    _, other_key, _ = tls_cert.ensure_cert(other)
    key.write_bytes(other_key.read_bytes())
    assert tls_cert._usable(cert, key) is False
    _, _, fp2 = tls_cert.ensure_cert(tmp_path)
    assert fp2 != fp1 and tls_cert._usable(cert, key) is True


# -- A08-015, A08-016, A08-011, A07-006 ---------------------------------------

def test_the_page_follows_the_registered_edition(monkeypatch):
    from flask import Flask
    monkeypatch.delenv("SVCS_EDITION", raising=False)
    base = Path(app_module.__file__).parent / "web"

    def page(edition):
        flask_app = Flask(__name__, template_folder=str(base / "templates"),
                          static_folder=str(base / "static"))
        app_module.register_blueprints(flask_app, edition=edition)
        return flask_app.test_client().get("/").get_data(as_text=True)

    assert page("field") != page("server")


def test_timelapses_at_different_speeds_get_different_names(tmp_path, monkeypatch):
    from surveillance.server.routes import timelapse_bp
    monkeypatch.setattr(timelapse_bp, "allowed_media_roots", lambda: [tmp_path])

    def fake(src, out, speed):
        Path(out).write_bytes(b"t")
        return True, str(out)

    monkeypatch.setattr(timelapse_bp, "make_timelapse", fake)
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"x")
    client = app_module.app.test_client()
    names = set()
    for speed in (8, 8.5, 8, 8):
        resp = client.post("/api/timelapse", json={"path": str(clip), "speed": speed})
        assert resp.status_code == 200
        names.add(resp.get_json()["filename"])
    assert len(names) == 4


def test_config_import_with_an_infinite_number_is_not_a_500():
    resp = app_module.app.test_client().post("/api/config/import", data='{"svcs_config_version": "1.0", "segment_seconds": 1e999}',
                                             content_type="application/json")
    assert resp.status_code == 200


def test_keygen_reports_an_unwritable_folder_instead_of_crashing(saved_status, tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with _state_lock:
        _status["config"] = {"output_dir": str(blocker / "sub")}
    resp = app_module.app.test_client().post("/api/keygen", json={})
    assert resp.status_code == 500 and str(tmp_path) not in resp.get_data(as_text=True)


def test_without_a_saved_output_dir_uploads_and_storage_use_the_default(saved_status, tmp_path, monkeypatch):
    from surveillance.server.routes import files_bp
    monkeypatch.setattr(files_bp, "_default_output_dir", lambda: tmp_path / "default")
    monkeypatch.setattr(upload_storage_mod, "_default_output_dir", lambda: tmp_path / "default")
    assert files_bp._upload_dir() == tmp_path / "default" / "uploads"
