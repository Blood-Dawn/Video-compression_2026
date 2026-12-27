"""The demo MediaMTX server must bind loopback only (audit A03-003)."""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from surveillance.media import rtsp_server  # noqa: E402


def _manager(monkeypatch, tmp_path):
    binary = tmp_path / "mediamtx"
    binary.write_text("")
    server = rtsp_server.RtspServerManager.__new__(rtsp_server.RtspServerManager)
    import threading
    server._lock = threading.Lock()
    server._server_running = False
    server._downloading = False
    server._proc = None
    server._server_error = None
    monkeypatch.setattr(server, "resolved_binary", lambda: binary)
    popen = MagicMock()
    monkeypatch.setattr(rtsp_server.subprocess, "Popen", popen)
    monkeypatch.setattr(rtsp_server, "_port_open", lambda: False)
    monkeypatch.setattr(rtsp_server, "_START_TIMEOUT_S", 0.1)
    return server, popen


def test_start_passes_a_loopback_only_config(monkeypatch, tmp_path):
    server, popen = _manager(monkeypatch, tmp_path)
    popen.return_value.poll.return_value = None

    server.start()

    assert server._server_running

    argv = popen.call_args.args[0]
    assert len(argv) == 2
    text = Path(argv[1]).read_text(encoding="utf-8")
    assert "rtspAddress: 127.0.0.1:" in text
    for proto in ("rtmp", "hls", "webrtc", "srt", "api", "metrics"):
        assert f"{proto}: no" in text
    assert "ips: ['127.0.0.1', '::1']" in text
    # MediaMTX 1.9.3 calls this key "protocols" and exits on unknown keys.
    assert "protocols: [tcp]" in text
    assert "rtspTransports" not in text


def test_start_reports_a_server_that_exits_at_once(monkeypatch, tmp_path):
    server, popen = _manager(monkeypatch, tmp_path)

    def exits(*args, **kwargs):
        kwargs["stdout"].write(b'ERR: json: unknown field "x"\n')
        proc = MagicMock()
        proc.poll.return_value = 1
        return proc

    popen.side_effect = exits

    with pytest.raises(RuntimeError, match='unknown field "x"'):
        server.start()
    assert not server._server_running
    assert "unknown field" in server._server_error


def test_start_refuses_a_busy_port(monkeypatch, tmp_path):
    server, popen = _manager(monkeypatch, tmp_path)
    monkeypatch.setattr(rtsp_server, "_port_open", lambda: True)

    with pytest.raises(RuntimeError, match="already in use"):
        server.start()
    popen.assert_not_called()


def test_start_waits_for_the_download_to_finish(monkeypatch, tmp_path):
    server, popen = _manager(monkeypatch, tmp_path)
    server._downloading = True

    with pytest.raises(RuntimeError, match="still downloading"):
        server.start()
    popen.assert_not_called()


def test_urls_name_the_address_the_server_binds(monkeypatch, tmp_path):
    # "localhost" resolves to ::1 first on Windows and FFmpeg hangs there,
    # because the server listens on 127.0.0.1 only.
    server, popen = _manager(monkeypatch, tmp_path)
    popen.return_value.poll.return_value = None
    server._downloading = False
    server._push_proc = None
    server._pushing = False
    server._push_source = None
    server._push_stream = None
    server._download_progress = None
    server._download_error = None
    server.start()

    server.push("clip.mp4")

    assert popen.call_args.args[0][-1] == "rtsp://127.0.0.1:8554/live"
    assert server.get_state()["rtsp_url"] == "rtsp://127.0.0.1:8554/live"
