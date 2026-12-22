"""Correctness fixes from the S07 and S10 reviews of dashboard routes and services.

S07-004: two HLS starts at once launch one annotator, not two.
S07-005: encrypt honors the encrypted folder chosen in Setup.
S10-002: Scan Now and the daemon never compress the same clip twice.
S10-027: metadata.db defaults to the app's output folder, not the repo's.
S10-034: a demo that cannot import reports an error instead of "queued".
S10-045 / S10-046: HLS failures free the slot and say why.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import surveillance.server.app as gui_module  # noqa: E402


def _route_module(endpoint_suffix):
    for name, fn in gui_module.app.view_functions.items():
        if name.endswith(endpoint_suffix):
            return sys.modules[fn.__module__]
    raise LookupError(endpoint_suffix)


# S07-004 -------------------------------------------------------------------

@pytest.fixture()
def hls(monkeypatch, tmp_path):
    hb = _route_module("api_hls_start")
    release = threading.Event()
    started = []

    def fake_annotator(input_source, hls_dir, mode_label, stop_event):
        started.append(input_source)
        release.wait(5)

    def slow_dir_for(camera_id, output_dir):
        # Widens the window between the running check and the claim.
        time.sleep(0.2)
        return tmp_path / "hls" / camera_id

    monkeypatch.setattr(hb, "_hls_annotator_thread", fake_annotator)
    monkeypatch.setattr(hb, "_hls_dir_for", slow_dir_for)
    with hb._hls_lock:
        hb._hls_state.update(running=False, error=None)
    gui_module.app.config["TESTING"] = True
    yield hb, started
    release.set()
    with hb._hls_lock:
        hb._hls_state.update(running=False, error=None)


def test_two_concurrent_hls_starts_launch_one_annotator(hls):
    hb, started = hls
    codes = []

    def start():
        client = gui_module.app.test_client()
        r = client.post("/api/hls/start", json={"input_source": "0", "camera_id": "cam_r"})
        codes.append(r.status_code)

    threads = [threading.Thread(target=start) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(codes) == [200, 409]
    time.sleep(0.1)
    assert len(started) == 1


# S10-045 / S10-046 ---------------------------------------------------------

def _runner():
    import surveillance.server.services.hls_runner as hr
    return hr


class _OneFrameCap:
    def __init__(self, *a, **k):
        import numpy as np
        self._frames = [np.zeros((32, 32, 3), dtype="uint8")] * 3

    def isOpened(self):
        return True

    def get(self, prop):
        import cv2
        return {cv2.CAP_PROP_FRAME_WIDTH: 32.0, cv2.CAP_PROP_FRAME_HEIGHT: 32.0,
                cv2.CAP_PROP_FPS: 10.0}.get(prop, 0.0)

    def read(self):
        if self._frames:
            return True, self._frames.pop()
        return False, None

    def set(self, *a):
        return True

    def open(self, src):
        return True

    def release(self):
        pass


class _DeadFfmpeg:
    returncode = 1

    def __init__(self, cmd, stdin=None, stdout=None, stderr=None):
        stderr.write(b"Unknown encoder 'libx265'\n")
        stderr.flush()

        class _Pipe:
            def write(self, data):
                raise BrokenPipeError

            def close(self):
                pass

        self.stdin = _Pipe()

    def wait(self, timeout=None):
        return 1

    def poll(self):
        return 1


def _quiet_watchers(monkeypatch, hr):
    for name in ("_watch_first_segment", "_watch_segment_latency", "_hls_idle_watchdog"):
        monkeypatch.setattr(hr, name, lambda *a, **k: None)


def test_ffmpeg_exit_is_reported_with_its_reason(monkeypatch, tmp_path):
    hr = _runner()
    monkeypatch.setattr(hr.cv2, "VideoCapture", _OneFrameCap)
    monkeypatch.setattr(hr.subprocess, "Popen", _DeadFfmpeg)
    _quiet_watchers(monkeypatch, hr)
    with hr._hls_lock:
        hr._hls_state.update(running=True, error=None)
    stop = threading.Event()
    monkeypatch.setattr(hr, "_hls_stop_event", stop)
    hr._hls_annotator_thread("0", tmp_path, "Mode 0", stop)
    with hr._hls_lock:
        state = dict(hr._hls_state)
    assert state["running"] is False
    assert "code 1" in state["error"] and "libx265" in state["error"]


def test_setup_crash_frees_the_slot(monkeypatch, tmp_path):
    hr = _runner()
    import surveillance.engine.motion.background_subtraction as bs

    class _Boom:
        def __init__(self, *a, **k):
            raise RuntimeError("subtractor exploded")

    popen_calls = []
    monkeypatch.setattr(bs, "BackgroundSubtractor", _Boom)
    monkeypatch.setattr(hr.cv2, "VideoCapture", _OneFrameCap)
    monkeypatch.setattr(hr.subprocess, "Popen", lambda *a, **k: popen_calls.append(a))
    _quiet_watchers(monkeypatch, hr)
    with hr._hls_lock:
        hr._hls_state.update(running=True, error=None)
    stop = threading.Event()
    monkeypatch.setattr(hr, "_hls_stop_event", stop)
    hr._hls_annotator_thread("0", tmp_path, "Mode 0", stop)
    with hr._hls_lock:
        state = dict(hr._hls_state)
    assert state["running"] is False
    assert "subtractor exploded" in state["error"]
    assert popen_calls == [], "FFmpeg must not start when setup fails"


# S07-005 -------------------------------------------------------------------

def test_encrypt_writes_into_the_setup_encrypted_folder(tmp_path, monkeypatch):
    import surveillance.server.routes.encryption_bp as eb
    if not eb._CRYPTO_AVAILABLE:
        pytest.skip("cryptography not installed")
    out = tmp_path / "out"
    vault = tmp_path / "Vault"
    out.mkdir()
    vault.mkdir()
    clip = out / "clip.mp4"
    clip.write_bytes(b"segment" * 100)
    key = out / "camera.key"
    key.write_bytes(bytes(range(32)))
    monkeypatch.setitem(gui_module._status, "config",
                        {"output_dir": str(out), "encrypted_dir": str(vault)})
    gui_module.app.config["TESTING"] = True
    r = gui_module.app.test_client().post(
        "/api/encrypt", json={"file_path": str(clip), "key_file": str(key)})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert Path(body["enc_path"]).parent == vault.resolve()
    assert body["used_fallback"] is False


def test_encrypt_no_longer_trusts_the_repo_source_tree(monkeypatch, tmp_path):
    import surveillance.server.routes.encryption_bp as eb
    monkeypatch.setitem(gui_module._status, "config", {"output_dir": str(tmp_path)})
    repo_src = Path(eb.__file__).resolve().parents[1]
    roots = eb._safe_segment_roots()
    assert not any(repo_src == r or r in repo_src.parents for r in roots
                   if r != Path(r.anchor))


# S10-002 -------------------------------------------------------------------

def test_parallel_scans_compress_a_clip_once(monkeypatch, tmp_path):
    import surveillance.server.services.autocompress_runner as ac

    watch = tmp_path / "watch"
    watch.mkdir()
    (watch / "clip.mp4").write_bytes(b"x" * 64)
    calls = []
    gate = threading.Barrier(2)

    real_find = ac._find_candidates

    def find_then_wait(*a, **k):
        found = real_find(*a, **k)
        gate.wait(5)   # both passes hold the same candidate list
        return found

    def fake_process(f, *a, **k):
        calls.append(f.name)
        time.sleep(0.2)
        return {"file": f.name}

    monkeypatch.setattr(ac, "_find_candidates", find_then_wait)
    monkeypatch.setattr(ac, "_process_one", fake_process)
    monkeypatch.setattr(ac, "_cap_blocks", lambda *_: False)
    monkeypatch.setattr(ac.wf, "_is_fully_written", lambda *a, **k: True)
    monkeypatch.setattr(ac, "_record_batch_job", lambda *a, **k: None)

    threads = [threading.Thread(target=ac.scan_once, args=(str(watch), str(tmp_path / "out")))
               for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert calls == ["clip.mp4"]


# S10-027 -------------------------------------------------------------------

def test_db_default_is_the_app_output_folder(monkeypatch, tmp_path):
    import surveillance.server.services.db_helpers as dbh
    import surveillance.server.services.cloud_detection as cd

    monkeypatch.setitem(gui_module._status, "config", {})
    monkeypatch.setattr(cd, "_default_output_dir", lambda: str(tmp_path / "Videos" / "SVCS"))
    assert dbh._get_db_path() == tmp_path / "Videos" / "SVCS" / "metadata.db"
    with gui_module.app.test_request_context("/api/detections_by_hour"):
        assert dbh._get_archive_db_path() == (tmp_path / "Videos" / "SVCS" / "metadata.db").resolve()


def test_db_uses_configured_output_folder(monkeypatch, tmp_path):
    import surveillance.server.services.db_helpers as dbh

    monkeypatch.setitem(gui_module._status, "config", {"output_dir": str(tmp_path)})
    with gui_module.app.test_request_context("/api/detections_by_hour"):
        assert dbh._get_archive_db_path() == (tmp_path / "metadata.db").resolve()


# S10-034 -------------------------------------------------------------------

def test_demo_import_failure_reports_error(monkeypatch):
    import builtins
    import surveillance.server.services.demo_runner as dr

    real_import = builtins.__import__

    def failing_import(name, *a, **k):
        if name.endswith("surveillance.demo.run_demo"):
            raise ImportError("No module named 'matplotlib'")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", failing_import)
    with dr._demo_lock:
        dr._demo_state.update(running=True, status="queued", error=None)
    dr._run_demo_thread({})
    with dr._demo_lock:
        state = dict(dr._demo_state)
    assert state["running"] is False
    assert state["status"] == "error"
    assert "matplotlib" in state["error"]


# Review follow-up for PR 103 ------------------------------------------------

def test_a_stop_during_folder_preparation_does_not_leave_a_stream_running(hls):
    # The slot is claimed only after the folder is ready, in the same lock hold
    # that starts the thread, so a stop sent while a slow folder is still being
    # prepared finds nothing to stop and the start then runs on its own.
    hb, started = hls
    client = gui_module.app.test_client()
    result = {}

    def start():
        result["r"] = gui_module.app.test_client().post(
            "/api/hls/start", json={"input_source": "0", "camera_id": "cam_s"})

    t = threading.Thread(target=start)
    t.start()
    time.sleep(0.05)  # the start is inside the slow folder lookup
    with hb._hls_lock:
        assert hb._hls_state["running"] is False
    stop = client.post("/api/hls/stop")
    assert stop.status_code == 409  # nothing was claimed yet
    t.join(10)
    assert result["r"].status_code == 200
    assert hb._hls_state["running"] is True


def test_a_failed_thread_start_releases_the_slot(hls, monkeypatch):
    hb, started = hls

    class _Boom(threading.Thread):
        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(hb.threading, "Thread", _Boom)
    r = gui_module.app.test_client().post(
        "/api/hls/start", json={"input_source": "0", "camera_id": "cam_t"})
    assert r.status_code == 500
    with hb._hls_lock:
        assert hb._hls_state["running"] is False


def test_a_refused_second_start_does_not_delete_the_running_streams_files(hls, tmp_path):
    hb, started = hls
    c = gui_module.app.test_client()
    assert c.post("/api/hls/start", json={"input_source": "0", "camera_id": "cam_u"}).status_code == 200
    seg = tmp_path / "hls" / "cam_u" / "seg0.ts"
    seg.write_bytes(b"video")
    assert c.post("/api/hls/start", json={"input_source": "0", "camera_id": "cam_u"}).status_code == 409
    assert seg.exists()


def test_the_hls_ffmpeg_command_silences_progress_output():
    cmd = _runner()._build_hls_ffmpeg_cmd(640, 480, 10.0, 20, Path("out") / "playlist.m3u8")
    assert "-nostats" in cmd
    assert cmd[cmd.index("-loglevel") + 1] == "error"


def test_credentials_in_ffmpeg_and_exception_text_are_scrubbed_from_the_status():
    hr = _runner()
    import io
    err = io.BytesIO(b"[tcp] rtsp://admin:hunter2@192.168.1.5/stream: Connection refused\n")
    assert "hunter2" not in hr._ffmpeg_stderr_tail(err)
