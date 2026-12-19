"""Correctness fixes from the S05 review of the launcher and demo writer.

S05-001: run_gui starts the HTTPS listener on the same tls_cert module the
         token route reads, so phone pairing gets the HTTPS URL and pin.
S05-002: the automatic extras sync is --inexact, so it keeps the plate reader.
S05-017: H264Writer reports FFmpeg failures with FFmpeg's own message.
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

RUN_GUI = Path(__file__).resolve().parents[2] / "run_gui.py"


def _load_run_gui():
    spec = importlib.util.spec_from_file_location("run_gui_s05_test", RUN_GUI)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# S05-001 -------------------------------------------------------------------

def test_https_listener_state_lands_where_the_token_route_reads_it(monkeypatch):
    import surveillance.server.app
    import surveillance.server.security.tls_cert as route_side

    started = []

    def fake_listener(app, host):
        started.append(host)
        return {"port": 5443, "fingerprint": "ab" * 32}

    class _App:
        def run(self, **kwargs):
            pass

    monkeypatch.setattr(route_side, "start_https_listener", fake_listener)
    monkeypatch.setattr(surveillance.server.app, "create_app", lambda: _App())
    monkeypatch.setattr(sys, "argv", ["run_gui", "--host", "127.0.0.1",
                                      "--no-browser", "--no-sync"])
    _load_run_gui().main()
    assert started == ["127.0.0.1"], "run_gui used a different tls_cert module"


# S05-002 -------------------------------------------------------------------

def test_extras_sync_is_inexact(monkeypatch, tmp_path):
    mod = _load_run_gui()
    seen = {}

    class _Done:
        returncode = 0

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return _Done()

    monkeypatch.setattr(mod, "_running_inside_uv", lambda: False)
    monkeypatch.setattr(mod, "_SYNC_STAMP", tmp_path / "stamp")
    monkeypatch.setattr(mod.shutil, "which", lambda name: "/usr/bin/uv")
    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    mod._ensure_extras_installed(["enhance"])
    assert seen["cmd"][:3] == ["/usr/bin/uv", "sync", "--inexact"]
    assert seen["cmd"][3:] == ["--extra", "enhance"]


# S05-017 -------------------------------------------------------------------

_needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None,
                                   reason="ffmpeg binary not installed")


def _writer(tmp_path, w, h):
    from surveillance.demo.video_writer import H264Writer

    return H264Writer(tmp_path / "out.mp4", 10.0, w, h)


@_needs_ffmpeg
def test_odd_frame_size_raises_with_ffmpeg_reason(tmp_path):
    # libx264 with yuv420p rejects odd dimensions.
    writer = _writer(tmp_path, 33, 21)
    with pytest.raises(RuntimeError, match="FFmpeg"):
        for _ in range(30):
            writer.write(np.zeros((21, 33, 3), dtype=np.uint8))
        writer.release()


@_needs_ffmpeg
def test_good_encode_releases_cleanly(tmp_path):
    writer = _writer(tmp_path, 32, 32)
    for _ in range(5):
        writer.write(np.zeros((32, 32, 3), dtype=np.uint8))
    writer.release()
    assert (tmp_path / "out.mp4").stat().st_size > 0


class _FailedProc:
    stdin = None
    returncode = 1

    def wait(self, timeout=None):
        return 1

    def poll(self):
        return 1


def test_nonzero_exit_is_an_error(tmp_path, monkeypatch):
    from surveillance.demo import video_writer

    monkeypatch.setattr(video_writer.subprocess, "Popen", lambda *a, **k: _FailedProc())
    writer = _writer(tmp_path, 32, 32)
    with pytest.raises(RuntimeError, match="exited 1"):
        writer.release()


def test_context_manager_keeps_the_original_error(tmp_path, monkeypatch):
    from surveillance.demo import video_writer

    monkeypatch.setattr(video_writer.subprocess, "Popen", lambda *a, **k: _FailedProc())
    with pytest.raises(KeyError):
        with _writer(tmp_path, 32, 32):
            raise KeyError("original")
