"""The demo MediaMTX server must bind loopback only (audit A03-003)."""

import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from surveillance.media import rtsp_server  # noqa: E402


def test_start_passes_a_loopback_only_config(monkeypatch, tmp_path):
    binary = tmp_path / "mediamtx"
    binary.write_text("")
    server = rtsp_server.RtspServerManager.__new__(rtsp_server.RtspServerManager)
    import threading
    server._lock = threading.Lock()
    server._server_running = False
    server._proc = None
    server._server_error = None
    monkeypatch.setattr(server, "resolved_binary", lambda: binary)
    popen = MagicMock()
    monkeypatch.setattr(rtsp_server.subprocess, "Popen", popen)

    server.start()

    argv = popen.call_args.args[0]
    assert len(argv) == 2
    text = Path(argv[1]).read_text(encoding="utf-8")
    assert "rtspAddress: 127.0.0.1:" in text
    for proto in ("rtmp", "hls", "webrtc", "srt", "api", "metrics"):
        assert f"{proto}: no" in text
    assert "ips: ['127.0.0.1', '::1']" in text
