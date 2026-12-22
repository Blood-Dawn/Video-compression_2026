"""
tests/security/test_camera_password_redaction.py

Cleanup review S01-003, S10-059, S11-031, S17-049: a camera password in an
RTSP URL must never reach a log line, an exception message, the dashboard log
stream or the job history file, including passwords that contain '@' or '/'.
"""

import logging
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.telemetry.redact import scrub_url_credentials  # noqa: E402

TRICKY = [
    ("rtsp://admin:hunter2@10.0.0.5:554/s", "hunter2"),
    ("rtsp://admin:p@ss@10.0.0.5/s", "p@ss"),
    ("rtsp://admin:pa/ss@10.0.0.2/s", "pa/ss"),
    ("rtsp://admin:a@b/c@d@cam.local:554/live", "a@b/c@d"),
]


@pytest.mark.parametrize("url,secret", TRICKY)
@pytest.mark.parametrize("keep", [True, False])
def test_scrubber_removes_the_whole_password(url, secret, keep):
    out = scrub_url_credentials(f"could not open {url} after 3 tries", keep_username=keep)
    assert secret not in out
    # Nothing from inside the userinfo survives, not even a fragment.
    userinfo = url.split("://", 1)[1].rsplit("@", 1)[0]
    for fragment in userinfo.split(":", 1)[1].replace("/", "@").split("@"):
        assert f"{fragment}@" not in out and f":{fragment}" not in out
    assert out.startswith("could not open rtsp://") and out.endswith(" after 3 tries")


def test_scrubber_keeps_the_camera_identifiable():
    out = scrub_url_credentials("rtsp://admin:pa/ss@10.0.0.2:554/stream1")
    assert out == "rtsp://admin:***@10.0.0.2:554/stream1"


@pytest.mark.parametrize("text", ["0", r"C:\Videos\a.mp4", "rtsp://10.0.0.2/s",
                                  "rtsp://admin@10.0.0.2/s", "mail me at a@b.c"])
def test_text_without_a_password_is_unchanged(text):
    assert scrub_url_credentials(text) == text


@pytest.mark.parametrize("url,secret", TRICKY)
def test_redact_input_source_handles_tricky_passwords(url, secret):
    from surveillance.server.security.path_safety import redact_input_source
    out = redact_input_source(url)
    assert secret not in out and "***" in out


@pytest.mark.parametrize("url,secret", TRICKY)
def test_job_history_never_stores_the_password(tmp_path, monkeypatch, url, secret):
    from surveillance.server.services import job_history as jh
    monkeypatch.setattr(jh._paths, "state_file", lambda name: tmp_path / name)
    jh.record_job("pipeline", label=url, error=f"Cannot open stream: {url}")
    raw = (tmp_path / "job_history.json").read_text(encoding="utf-8")
    assert secret not in raw


def test_stream_open_error_does_not_carry_the_password():
    from surveillance.media.frame_source import FrameSource
    url = "rtsp://admin:p@ss/word@127.0.0.1:9/none"
    src = FrameSource.__new__(FrameSource)
    with pytest.raises(RuntimeError) as exc:
        src._init_video_url(url)
    assert "p@ss/word" not in str(exc.value)
    assert "127.0.0.1" in str(exc.value)


def test_every_dashboard_log_handler_scrubs_passwords():
    from surveillance.server import logging_setup as ls
    secret = "s3cr@t/pw"
    url = f"rtsp://admin:{secret}@10.0.0.5:554/s"
    try:
        raise RuntimeError(f"Cannot open stream: {url}")
    except RuntimeError:
        exc_info = sys.exc_info()
    for handler in (ls._queue_handler, ls._file_handler, ls._console_handler):
        rec = logging.LogRecord("surveillance.server.app", logging.ERROR, __file__, 1,
                                "Source: %s", (url,), exc_info)
        assert handler.filter(rec)
        text = handler.format(rec)
        assert secret not in text
        assert "10.0.0.5" in text
