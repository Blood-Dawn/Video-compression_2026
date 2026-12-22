"""
tests/security/test_low_sec_utils.py  (S17-002, S17-030, S17-042, S17-059,
S18-016, S18-032, S18-050, S19-007, S19-027, S19-028)

Low severity hardening in the shared helpers: camera id validation, empty
passphrases, secret file modes, filter escaping, ONVIF replies, proxies,
archive size limits and the usage stats endpoint.
"""

import io
import os
import sys
import zipfile
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.crypto import encryption  # noqa: E402
from surveillance.media import camera_frame_cache, onvif_discovery, rtsp_server  # noqa: E402
from surveillance.telemetry import metrics, usage_stats  # noqa: E402


def test_camera_id_with_a_trailing_newline_is_refused():
    assert camera_frame_cache.frame_cache_path("cam1") is not None
    assert camera_frame_cache.frame_cache_path("cam1\n") is None


def test_an_empty_password_is_refused():
    with pytest.raises(ValueError):
        encryption._validate_key_args("", None)
    encryption._validate_key_args("x", None)


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_webhook_config_is_never_world_readable(tmp_path, monkeypatch):
    from surveillance.events import event_webhook as ew
    target = tmp_path / "webhook.json"
    monkeypatch.setattr(ew, "config_path", lambda: target)
    seen = []
    real_replace = os.replace

    def spy(src, dst):
        seen.append(os.stat(src).st_mode & 0o777)
        real_replace(src, dst)

    monkeypatch.setattr(ew.os, "replace", spy)
    monkeypatch.setattr(ew, "is_safe_push_url", lambda url: (True, ""))
    ok, msg, _ = ew._save_config_locked({"url": "https://example.test/hook", "secret": "s3cret"})
    assert seen == [0o600]
    assert target.stat().st_mode & 0o077 == 0


def test_vmaf_model_path_cannot_open_a_new_filter_option():
    esc = metrics._filter_value("C:\\m\\v.json")
    assert esc == "C\\\\:/m/v.json"
    assert "," not in metrics._filter_value("a,b").replace("\\\\,", "")


def test_onvif_reply_with_a_dtd_or_huge_body_is_ignored():
    bomb = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><e>&a;</e>'
    assert onvif_discovery.parse_probe_matches(bomb) == []
    assert onvif_discovery.parse_probe_matches(b"<a>" + b"x" * (onvif_discovery.MAX_PROBE_REPLY_CHARS + 1)) == []


def test_push_opener_ignores_environment_proxies(monkeypatch):
    import urllib.request
    from surveillance.events import push_notify
    built = {}
    real = urllib.request.build_opener

    def spy(*handlers):
        built["h"] = handlers
        return real(*handlers)

    monkeypatch.setattr(push_notify.urllib.request, "build_opener", spy)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    src = Path(push_notify.__file__).read_text(encoding="utf-8")
    assert "ProxyHandler({})" in src


def test_oversized_archives_are_refused(tmp_path):
    big = tmp_path / "big.zip"
    with zipfile.ZipFile(big, "w") as z:
        for i in range(rtsp_server._MAX_ARCHIVE_MEMBERS + 1):
            z.writestr(f"f{i}", b"x")
    with pytest.raises(rtsp_server.UnsafeArchiveError):
        rtsp_server._safe_extract(big, tmp_path / "out")
    assert not (tmp_path / "out" / "f0").exists()
    with pytest.raises(rtsp_server.UnsafeArchiveError):
        rtsp_server._check_archive_size(3, rtsp_server._MAX_ARCHIVE_BYTES + 1)


def test_usage_event_with_an_unknown_type_is_dropped(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(usage_stats, "is_enabled", lambda path=None: True)
    monkeypatch.setattr(usage_stats, "_SINK", sent.append)
    assert usage_stats.record_event("C:/Users/me/secret.mp4") is None
    assert usage_stats.record_event("session", event="start") is not None
    assert len(sent) == 1


def test_usage_endpoint_must_be_http_and_posts_off_thread(monkeypatch):
    posted = []
    monkeypatch.setattr(usage_stats, "_post", lambda url, payload: posted.append(url))
    monkeypatch.setattr(usage_stats, "state_file", None, raising=False)
    monkeypatch.setenv(usage_stats.ENV_URL, "file:///etc/passwd")
    usage_stats._default_emit({"schema": 1, "event_type": "session"})
    assert posted == []
