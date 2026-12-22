"""Edge cases pinned while the security validators were split into helpers."""
import pytest

from surveillance.events import push_notify
from surveillance.server.security import path_safety


@pytest.mark.parametrize("src", [
    "rtsp://0xa9fea9fe/stream",
    "rtsp://2852039166/stream",
    "rtsp://0251.0376.0251.0376/stream",
    "rtsp://169.254.169.254/latest",
    "rtsp://[::ffff:169.254.169.254]/x",
    "rtsp://[fe80::1]/x",
    "rtsp://metadata.google.internal./x",
    "file:///etc/passwd",
])
def test_input_source_rejects_internal_spellings(src):
    ok, why = path_safety.is_safe_input_source(src)
    assert not ok and why


@pytest.mark.parametrize("src", ["0", "C:\\clips\\a.mp4", "clips/a.mp4", "rtsp://192.168.1.20/s"])
def test_input_source_allows_local_and_lan(src):
    assert path_safety.is_safe_input_source(src) == (True, "")


@pytest.mark.parametrize("url,needle", [
    ("", "empty"),
    ("http://" + "a" * 2100, "too long"),
    ("ftp://example.com/t", "scheme"),
    ("http://user:pw@example.com/t", "credentials"),
    ("http:///topic", "no host"),
    ("http://metadata.google.internal./t", "metadata"),
])
def test_check_url_rejections(url, needle):
    ok, why, _addrs, _host = push_notify._check_url(
        url, require_path=True, label="push", credential_field="token field")
    assert not ok and needle in why


def test_check_url_requires_topic_path():
    ok, why, _a, _h = push_notify._check_url(
        "http://192.168.1.50:8080", require_path=True, label="push", credential_field="x")
    assert not ok and "topic" in why


def test_device_report_only_marks_real_changes():
    from surveillance.server.security import device_tokens as dt

    class T:
        device_name = None
        mac = None
        custom_label = False
        label = ""
        def __init__(self):
            self.label = ""
    t = T()
    t.id = "a"
    assert dt._apply_device_report(t, "Pixel", "aa:bb") is True
    assert dt._apply_device_report(t, "Pixel", "aa:bb") is False
