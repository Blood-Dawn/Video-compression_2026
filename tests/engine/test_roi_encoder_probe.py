"""Audio probe uses the resolved ffprobe with the protocol whitelist (audit A03-001, A03-008)."""

import logging
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from surveillance.engine.compression import roi_encoder  # noqa: E402
from surveillance.engine.compression import segment_audio  # noqa: E402


def _probe(tmp_path, monkeypatch, body):
    script = tmp_path / "fakeprobe"
    script.write_text(f"#!{sys.executable}\n{body}\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(segment_audio, "ffprobe_path", lambda: str(script))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    enc = roi_encoder.ROIEncoder.__new__(roi_encoder.ROIEncoder)
    return enc._probe_has_audio("clip.mp4")


@pytest.mark.skipif(os.name == "nt", reason="shebang script")
def test_audio_found_through_resolved_ffprobe_with_whitelist(tmp_path, monkeypatch):
    argv_log = tmp_path / "argv.txt"
    body = f"import sys\nopen({str(argv_log)!r}, 'w').write(' '.join(sys.argv[1:]))\nprint('1')"
    assert _probe(tmp_path, monkeypatch, body) is True
    assert "-protocol_whitelist file,pipe" in argv_log.read_text()


@pytest.mark.skipif(os.name == "nt", reason="shebang script")
def test_no_audio_stream_is_false(tmp_path, monkeypatch):
    assert _probe(tmp_path, monkeypatch, "print('')") is False


def test_missing_probe_warns(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(segment_audio, "ffprobe_path", lambda: str(tmp_path / "nope"))
    enc = roi_encoder.ROIEncoder.__new__(roi_encoder.ROIEncoder)
    with caplog.at_level(logging.WARNING):
        assert enc._probe_has_audio("clip.mp4") is False
    assert "Audio probe failed" in caplog.text
