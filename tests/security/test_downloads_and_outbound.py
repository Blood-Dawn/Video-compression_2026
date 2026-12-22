"""Downloads are pinned, saved credentials stay on saved URLs, LAN data stays local.

Covers cleanup findings S19-001/002 (MediaMTX download), S18-047 (push test
token), S18-031 (ONVIF XAddr spoofing), S02-014 (torch fallback weights),
S17-028 (fsync before deleting plaintext), S19-010 (unlock copies) and
S30-020/021 (traffic footage scraper).
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.events import event_webhook, push_notify  # noqa: E402
from surveillance.media import rtsp_server  # noqa: E402
from surveillance.crypto import encryption  # noqa: E402
from surveillance.crypto import svcs_unlock  # noqa: E402
from surveillance.media.onvif_discovery import parse_probe_matches  # noqa: E402


# -- a small local HTTP server ------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    body = b""
    stall = False
    received: list = []

    def do_GET(self):  # noqa: N802
        if _Handler.stall:
            self.send_response(200)
            self.send_header("Content-Length", str(len(_Handler.body) + 10))
            self.end_headers()
            self.wfile.write(_Handler.body[:4])
            self.wfile.flush()
            time.sleep(3)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(_Handler.body)))
        self.end_headers()
        self.wfile.write(_Handler.body)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        _Handler.received.append({k.lower(): v for k, v in self.headers.items()})
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        return


@pytest.fixture
def server():
    _Handler.body = b""
    _Handler.stall = False
    _Handler.received = []
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    srv.daemon_threads = True
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_port}"
    finally:
        srv.shutdown()
        srv.server_close()


# -- MediaMTX download --------------------------------------------------------


def test_every_platform_asset_has_a_pinned_hash(monkeypatch):
    combos = [("Linux", "x86_64"), ("Linux", "aarch64"), ("Linux", "armv7l"),
              ("Darwin", "arm64"), ("Darwin", "x86_64"),
              ("Windows", "AMD64"), ("Windows", "ARM64")]
    for system, machine in combos:
        monkeypatch.setattr(rtsp_server.platform, "system", lambda s=system: s)
        monkeypatch.setattr(rtsp_server.platform, "machine", lambda m=machine: m)
        fname, _exe = rtsp_server._platform_asset()
        assert fname in rtsp_server.MEDIAMTX_SHA256, (system, machine, fname)


def test_linux_arm64_uses_the_published_asset_name(monkeypatch):
    monkeypatch.setattr(rtsp_server.platform, "system", lambda: "Linux")
    monkeypatch.setattr(rtsp_server.platform, "machine", lambda: "aarch64")
    fname, _ = rtsp_server._platform_asset()
    assert fname.endswith("_linux_arm64v8.tar.gz")


def test_fetch_verified_keeps_a_matching_file(server, tmp_path):
    _Handler.body = b"archive bytes" * 1000
    dest = tmp_path / "a.tar.gz"
    seen = []
    rtsp_server._fetch_verified(server + "/a", dest,
                                hashlib.sha256(_Handler.body).hexdigest(), seen.append)
    assert dest.read_bytes() == _Handler.body
    assert seen and seen[-1] == 100
    assert not (tmp_path / "a.tar.gz.part").exists()


def test_fetch_verified_refuses_a_wrong_hash_and_leaves_nothing(server, tmp_path):
    _Handler.body = b"tampered"
    dest = tmp_path / "a.tar.gz"
    with pytest.raises(rtsp_server.DownloadIntegrityError):
        rtsp_server._fetch_verified(server + "/a", dest, "0" * 64)
    assert list(tmp_path.iterdir()) == []


def test_fetch_verified_times_out_on_a_stalled_server(server, tmp_path, monkeypatch):
    _Handler.body = b"x" * 100
    _Handler.stall = True
    monkeypatch.setattr(rtsp_server, "_DOWNLOAD_TIMEOUT_S", 0.5)
    dest = tmp_path / "a.tar.gz"
    start = time.monotonic()
    with pytest.raises(OSError):
        rtsp_server._fetch_verified(server + "/a", dest, "0" * 64)
    assert time.monotonic() - start < 2.5
    assert list(tmp_path.iterdir()) == []


def test_download_never_extracts_an_unverified_archive(server, tmp_path, monkeypatch):
    _Handler.body = b"not the pinned archive"
    monkeypatch.setattr(rtsp_server, "_GITHUB_BASE", server)
    extracted = []
    monkeypatch.setattr(rtsp_server, "_safe_extract", lambda *a: extracted.append(a))
    mgr = rtsp_server.RtspServerManager(tools_dir=tmp_path)
    with pytest.raises(rtsp_server.DownloadIntegrityError):
        mgr._do_download(None)
    assert extracted == []


def test_download_source_has_no_urlretrieve():
    text = (SRC / "surveillance" / "media" / "rtsp_server.py").read_text(encoding="utf-8")
    assert "urlretrieve" not in text


# -- saved push token and webhook secret --------------------------------------


def test_push_test_does_not_send_saved_token_to_an_unsaved_url(server):
    ok, err, _ = push_notify.save_config({
        "enabled": True, "topic_url": server + "/saved", "token": "tk_secret"})
    assert ok, err
    ok, detail = push_notify.send_test(topic_url=server + "/attacker")
    assert ok, detail
    assert "authorization" not in _Handler.received[-1]


def test_push_test_keeps_saved_token_for_the_saved_url(server):
    ok, err, _ = push_notify.save_config({
        "enabled": True, "topic_url": server + "/saved", "token": "tk_secret"})
    assert ok, err
    ok, detail = push_notify.send_test(topic_url=server + "/saved")
    assert ok, detail
    assert _Handler.received[-1]["authorization"] == "Bearer tk_secret"


def test_push_test_uses_a_token_given_with_the_new_url(server):
    push_notify.save_config({"enabled": True, "topic_url": server + "/saved",
                             "token": "tk_secret"})
    ok, detail = push_notify.send_test(topic_url=server + "/new", token="tk_new")
    assert ok, detail
    assert _Handler.received[-1]["authorization"] == "Bearer tk_new"


def test_webhook_test_does_not_sign_with_saved_secret_for_an_unsaved_url(server):
    ok, err, _ = event_webhook.save_config({
        "enabled": True, "url": server + "/saved", "secret": "sh_secret"})
    assert ok, err
    ok, detail = event_webhook.send_test(url=server + "/attacker")
    assert ok, detail
    assert "x-svcs-signature" not in _Handler.received[-1]
    ok, detail = event_webhook.send_test(url=server + "/saved")
    assert ok, detail
    assert "x-svcs-signature" in _Handler.received[-1]


# -- ONVIF discovery -----------------------------------------------------------


def _probe(xaddr: str) -> str:
    return f"""<?xml version="1.0"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
 xmlns:a="http://schemas.xmlsoap.org/ws/2004/08/addressing"
 xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery">
 <s:Body><d:ProbeMatches><d:ProbeMatch>
  <a:EndpointReference><a:Address>urn:uuid:x</a:Address></a:EndpointReference>
  <d:XAddrs>{xaddr}</d:XAddrs>
 </d:ProbeMatch></d:ProbeMatches></s:Body></s:Envelope>"""


@pytest.mark.parametrize("xaddr", [
    "http://evil.example.com/onvif/device_service",
    "http://8.8.8.8/onvif/device_service",
    "http://127.0.0.1/onvif/device_service",
])
def test_onvif_reply_cannot_point_a_camera_off_the_lan(xaddr):
    devs = parse_probe_matches(_probe(xaddr), source_ip="192.168.1.77")
    assert devs[0].address == "192.168.1.77"


def test_onvif_keeps_a_private_address_from_a_multi_homed_camera():
    devs = parse_probe_matches(_probe("http://10.0.0.9/onvif/device_service"),
                               source_ip="192.168.1.77")
    assert devs[0].address == "10.0.0.9"


# -- torch fallback weights ----------------------------------------------------


def test_torch_fallback_never_loads_weights_from_the_working_directory(tmp_path, monkeypatch):
    calls = []

    class FakeYOLO:
        def __init__(self, path):
            calls.append(path)

    fake = type(sys)("ultralytics")
    fake.YOLO = FakeYOLO
    monkeypatch.setitem(sys.modules, "ultralytics", fake)
    (tmp_path / "yolov8n.pt").write_bytes(b"planted pickle")
    monkeypatch.chdir(tmp_path)
    from surveillance.engine.detection import onnx_backend
    monkeypatch.setattr(onnx_backend, "_default_model_path",
                        lambda: tmp_path / "app" / "yolov8n.onnx")
    from surveillance.engine.detection.object_filter import ObjectFilter
    of = ObjectFilter.__new__(ObjectFilter)
    of._device = "cpu"
    of._available = False
    of._backend = None
    of._load_torch()
    assert calls == []
    assert of._available is False

    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "yolov8n.pt").write_bytes(b"real weights")
    of._load_torch()
    assert calls == [str(tmp_path / "app" / "yolov8n.pt")]


# -- encryption durability ----------------------------------------------------


def test_ciphertext_is_fsynced_before_the_plaintext_is_deleted(tmp_path, monkeypatch):
    events = []
    real_fsync = os.fsync
    real_unlink = Path.unlink

    def spy_fsync(fd):
        events.append("fsync")
        return real_fsync(fd)

    def spy_unlink(self, *a, **kw):
        if self.name == "clip.mp4":
            events.append("unlink-plaintext")
        return real_unlink(self, *a, **kw)

    monkeypatch.setattr(encryption.os, "fsync", spy_fsync)
    monkeypatch.setattr(Path, "unlink", spy_unlink)
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"v" * 4096)
    encryption.encrypt_file(src, key=encryption.generate_key())
    assert "unlink-plaintext" in events
    assert "fsync" in events[: events.index("unlink-plaintext")]


# -- SVCS Unlock copies --------------------------------------------------------


def test_cleanup_all_removes_every_unlocked_copy(tmp_path):
    key = encryption.generate_key()
    kf = tmp_path / "k.key"
    kf.write_bytes(key)
    outs = []
    for name in ("a.mp4", "b.mp4"):
        src = tmp_path / name
        src.write_bytes(b"x" * 100)
        enc = encryption.encrypt_file(src, key=key)
        outs.append(svcs_unlock.unlock(enc, keyfile=str(kf)))
    assert svcs_unlock.cleanup_all(outs) == []
    assert not any(o.parent.exists() for o in outs)


def test_remove_stale_only_touches_old_unlock_folders(tmp_path):
    old = tmp_path / "svcs_unlock_old"
    new = tmp_path / "svcs_unlock_new"
    other = tmp_path / "keep_me"
    for d in (old, new, other):
        d.mkdir()
        (d / "f").write_bytes(b"x")
    past = time.time() - 3 * 24 * 3600
    os.utime(old, (past, past))
    os.utime(other, (past, past))
    assert svcs_unlock.remove_stale(tmp_path) == 1
    assert not old.exists() and new.exists() and other.exists()


# -- traffic footage scraper ---------------------------------------------------


class _FakeTag(dict):
    pass


class _FakeSoup:
    """Just enough BeautifulSoup for the scraper: find_all("source") with .get("src")."""

    def __init__(self, text, _parser):
        self._text = text

    def find_all(self, name):
        import re
        return [_FakeTag(src=m) for m in re.findall(r'<%s[^>]*\bsrc="([^"]*)"' % name, self._text)]


def _load_scraper(monkeypatch):
    """bs4 and requests are not pinned dependencies, so stub them and always run."""
    import types
    bs4 = types.ModuleType("bs4")
    bs4.BeautifulSoup = _FakeSoup
    requests = types.ModuleType("requests")
    requests.get = lambda *a, **kw: None
    monkeypatch.setitem(sys.modules, "bs4", bs4)
    monkeypatch.setitem(sys.modules, "requests", requests)
    spec = importlib.util.spec_from_file_location(
        "pull_traffic_footage", ROOT / "scripts" / "data" / "pull_traffic_footage.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_scraper_keeps_tls_verification_and_only_web_urls(monkeypatch):
    mod = _load_scraper(monkeypatch)
    seen = {}

    class Resp:
        text = ('<source src="file:///etc/passwd.m3u8">'
                '<source src="concat:a.m3u8|b">'
                '<source src="/cams/one.m3u8">'
                ' https://cdn.example.org/two.m3u8 ')

        def raise_for_status(self):
            return None

    def fake_get(url, **kw):
        seen.update(kw)
        return Resp()

    monkeypatch.setattr(mod.requests, "get", fake_get)
    urls = [s["url"] for s in mod.scrape_gookami_streams(10)]
    assert seen.get("verify", True) is True
    assert sorted(urls) == ["https://cdn.example.org/two.m3u8",
                            "https://www.goakamai.org/cams/one.m3u8"]


def test_scraper_ffmpeg_call_has_a_protocol_whitelist(monkeypatch, tmp_path):
    mod = _load_scraper(monkeypatch)
    cmds = []

    class Done:
        returncode = 1
        stderr = ""

    monkeypatch.setattr(mod.subprocess, "run", lambda cmd, **kw: cmds.append(cmd) or Done())
    mod.record_stream({"id": "c", "url": "https://x.example/a.m3u8"}, tmp_path, 1)
    cmd = cmds[0]
    i = cmd.index("-protocol_whitelist")
    assert "file" not in cmd[i + 1].split(",")
    assert i < cmd.index("-i")
