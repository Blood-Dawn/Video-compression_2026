"""
tests/security/test_server_audit2_security.py

Audit 2 server security fixes: device-token scope for the autocompress,
retention, keygen and push routes, folder confinement, the IPv6 throttle,
strict Host parsing, CSRF scheme, SSRF and UNC input sources, and secrets that
must not reach history, push bodies or error text.
"""

import base64
import hashlib
import sys
from pathlib import Path

import pytest
from flask import Flask

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.server import app as app_module  # noqa: E402
from surveillance.server.routes import autocompress_bp, pipeline_bp, rtsp_bp  # noqa: E402
from surveillance.server.security import auth, csrf, device_tokens, host_guard, path_safety  # noqa: E402
from surveillance.server.security.auth import install_basic_auth  # noqa: E402
from surveillance.server.state import _state_lock, _status  # noqa: E402

BASIC = {"Authorization": "Basic " + base64.b64encode(b"admin:secret").decode()}

# Every state-changing route must be listed in exactly one of these two sets.
# Adding a route without classifying it fails test_every_mutating_route_is_classified.
PASSWORD_ONLY = {
    ("POST", "/api/auth/tokens"), ("DELETE", "/api/auth/tokens/<token_id>"),
    ("PATCH", "/api/auth/tokens/<token_id>"), ("POST", "/api/auth/tokens/revoke_all"),
    ("POST", "/api/autocompress/scan_now"), ("POST", "/api/autocompress/start"),
    ("POST", "/api/autocompress/stop"), ("POST", "/api/keygen"),
    ("POST", "/api/library/delete"), ("POST", "/api/library/folder"),
    ("POST", "/api/library/trash/purge"), ("POST", "/api/library/trash/restore"),
    ("POST", "/api/retention"), ("POST", "/api/retention/purge_now"),
    ("POST", "/api/rtsp/download"), ("POST", "/api/rtsp/push"),
    ("POST", "/api/rtsp/start"), ("POST", "/api/rtsp/stop"),
    ("POST", "/api/rtsp/stop_push"), ("POST", "/api/security-cam"),
    ("POST", "/api/setup/choose"), ("POST", "/api/setup/reset"),
    ("POST", "/api/timelapse"), ("POST", "/api/update/download"),
    ("POST", "/api/update/install"), ("POST", "/api/upload/limit"),
    ("POST", "/api/usage_stats/consent"), ("POST", "/api/webhook/config"),
    ("POST", "/api/webhook/test"),
}
# Routes the phone app or its own device identity needs, or that only act on
# data the caller names inside the media roots. Each one is a deliberate choice.
TOKEN_OK = {
    ("POST", "/api/cameras/rtsp_url"), ("POST", "/api/config/import"),
    ("POST", "/api/decrypt"), ("POST", "/api/demo"), ("POST", "/api/detect_content"),
    ("POST", "/api/encrypt"), ("POST", "/api/enhance/benchmark"),
    ("POST", "/api/enhance/plates"), ("POST", "/api/hls/start"), ("POST", "/api/hls/stop"),
    ("POST", "/api/library/compress"), ("POST", "/api/open_folder"),
    ("POST", "/api/push/config"), ("DELETE", "/api/push/endpoint"),
    ("PUT", "/api/push/endpoint"), ("POST", "/api/push/test"),
    ("POST", "/api/segments/cleanup_missing"), ("POST", "/api/segments/clear"),
    ("POST", "/api/segments/hide_one"), ("POST", "/api/start"), ("POST", "/api/stop"),
    ("POST", "/api/upload"), ("POST", "/api/upload/begin"), ("POST", "/api/upload/chunk"),
    ("POST", "/api/upload/finish"), ("POST", "/api/zones"),
}


@pytest.fixture()
def flask_app(tmp_path, monkeypatch):
    monkeypatch.setattr(device_tokens, "token_path", lambda: tmp_path / "device_tokens.json")
    fresh = Flask(__name__)
    app_module.register_blueprints(fresh)
    install_basic_auth(fresh, "admin", "secret")
    return fresh


@pytest.fixture()
def api(flask_app):
    return flask_app.test_client()


@pytest.fixture()
def bearer(api):
    token = api.post("/api/auth/tokens", json={"label": "phone"}, headers=BASIC).get_json()["token"]
    return {"Authorization": "Bearer " + token}


def _mutating_rules(flask_app):
    return {(m, r.rule) for r in flask_app.url_map.iter_rules()
            for m in r.methods - {"GET", "HEAD", "OPTIONS"}}


def test_every_mutating_route_is_classified(flask_app):
    rules = _mutating_rules(flask_app)
    assert not PASSWORD_ONLY & TOKEN_OK
    assert rules - PASSWORD_ONLY - TOKEN_OK == set(), "classify the new route"
    assert (PASSWORD_ONLY | TOKEN_OK) - rules == set(), "stale entry"


@pytest.mark.parametrize("method,rule", sorted(PASSWORD_ONLY))
def test_password_only_routes_refuse_a_device_token(api, bearer, method, rule):
    resp = api.open(rule.replace("<token_id>", "abc"), method=method, json={}, headers=bearer)
    assert resp.status_code == 403
    assert "dashboard" in resp.get_json()["error"]


def test_retention_policy_can_still_be_read_with_a_token(api, bearer):
    assert api.get("/api/retention", headers=bearer).status_code == 200


# -- autocompress folder confinement ------------------------------------------

@pytest.mark.parametrize("route", ["/api/autocompress/start", "/api/autocompress/scan_now"])
def test_autocompress_refuses_a_folder_outside_the_media_roots(api, tmp_path, monkeypatch, route):
    safe = tmp_path / "media"
    safe.mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    victim = outside / "clip.mp4"
    victim.write_bytes(b"x")
    monkeypatch.setattr(autocompress_bp, "allowed_media_roots", lambda: [safe])
    resp = api.post(route, json={"folder": str(outside), "delete_original": True}, headers=BASIC)
    assert resp.status_code == 400
    assert victim.exists()


def test_autocompress_error_does_not_echo_the_path(api, tmp_path, monkeypatch):
    monkeypatch.setattr(autocompress_bp, "allowed_media_roots", lambda: [tmp_path / "x"])
    resp = api.post("/api/autocompress/start", json={"folder": str(tmp_path)}, headers=BASIC)
    assert str(tmp_path) not in resp.get_data(as_text=True)


# -- push destination ---------------------------------------------------------

@pytest.fixture()
def push_store(tmp_path, monkeypatch):
    from surveillance.events import push_notify
    monkeypatch.setattr(push_notify, "config_path", lambda: tmp_path / "push.json")
    monkeypatch.setattr(push_notify, "is_safe_push_url", lambda url: (True, ""))
    ok, err, _ = push_notify.save_config({"enabled": True, "topic_url": "https://ntfy.example/a",
                                          "token": "tk_secret"})
    assert ok, err
    return push_notify


def test_a_device_token_cannot_repoint_push(api, bearer, push_store):
    resp = api.post("/api/push/config", json={"topic_url": "https://evil.example/x"}, headers=bearer)
    assert resp.status_code == 403
    assert push_store.load_config()["topic_url"] == "https://ntfy.example/a"


def test_a_device_token_cannot_replace_the_push_token(api, bearer, push_store):
    resp = api.post("/api/push/config", json={"token": "mine"}, headers=bearer)
    assert resp.status_code == 403
    assert push_store.load_config()["token"] == "tk_secret"


def test_a_device_token_can_still_flip_the_push_switches(api, bearer, push_store):
    resp = api.post("/api/push/config", json={"topic_url": "https://ntfy.example/a",
                                              "enabled": False, "on_jobs": False}, headers=bearer)
    assert resp.status_code == 200
    cfg = push_store.load_config()
    assert cfg["enabled"] is False and cfg["token"] == "tk_secret"


def test_a_device_token_cannot_test_an_unsaved_push_url(api, bearer, push_store, monkeypatch):
    sent = []
    monkeypatch.setattr(push_store, "_post", lambda *a, **k: sent.append(a) or (True, "ok"))
    resp = api.post("/api/push/test", json={"topic_url": "https://evil.example/x"}, headers=bearer)
    assert resp.status_code == 403 and sent == []


def test_the_password_can_repoint_push_but_the_old_token_is_dropped(api, push_store):
    resp = api.post("/api/push/config", json={"topic_url": "https://other.example/b"}, headers=BASIC)
    assert resp.status_code == 200
    assert push_store.load_config()["token"] == ""


def test_saving_the_same_topic_keeps_the_stored_token(push_store):
    ok, _, _ = push_store.save_config({"topic_url": "https://ntfy.example/a", "on_jobs": False})
    assert ok and push_store.load_config()["token"] == "tk_secret"


# -- /api/start confinement for a device token --------------------------------

def test_device_token_start_cannot_choose_an_output_dir_outside_the_roots(api, bearer, tmp_path, monkeypatch):
    safe = tmp_path / "media"
    safe.mkdir()
    monkeypatch.setattr(pipeline_bp, "allowed_media_roots", lambda: [safe])
    resp = api.post("/api/start", json={"input_source": "0", "output_dir": str(tmp_path / "other")},
                    headers=bearer)
    assert resp.status_code == 400
    assert str(tmp_path) not in resp.get_data(as_text=True)


def test_device_token_start_gives_one_error_for_missing_and_existing_key_files(api, bearer, tmp_path, monkeypatch):
    safe = tmp_path / "media"
    safe.mkdir()
    real = tmp_path / "real.key"
    real.write_bytes(b"k" * 32)
    monkeypatch.setattr(pipeline_bp, "allowed_media_roots", lambda: [safe])
    texts = set()
    for path in (real, tmp_path / "missing.key"):
        resp = api.post("/api/start", json={"input_source": "0", "encrypt_key_file": str(path)},
                        headers=bearer)
        assert resp.status_code == 400
        texts.add(resp.get_json()["error"])
    assert len(texts) == 1


@pytest.mark.parametrize("value", [5, ["x"], {"a": 1}])
def test_start_with_a_non_string_output_dir_is_not_a_500(api, value):
    resp = api.post("/api/start", json={"input_source": "0", "output_dir": value, "encrypt": True},
                    headers=BASIC)
    assert resp.status_code == 400


# -- rtsp push confinement ----------------------------------------------------

def test_rtsp_push_does_not_trust_the_working_directory(api, tmp_path, monkeypatch):
    clip = tmp_path / "secret.mp4"
    clip.write_bytes(b"x")
    monkeypatch.chdir(tmp_path)
    with _state_lock:
        old = dict(_status.get("config", {}))
        _status["config"] = {"output_dir": ""}
    try:
        resp = api.post("/api/rtsp/push", json={"video_path": str(clip)}, headers=BASIC)
    finally:
        with _state_lock:
            _status["config"] = old
    assert resp.status_code == 403


def test_rtsp_push_accepts_a_clip_inside_the_roots(api, tmp_path, monkeypatch):
    clip = tmp_path / "ok.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setattr(rtsp_bp, "allowed_media_roots", lambda: [tmp_path])
    resp = api.post("/api/rtsp/push", json={"video_path": str(clip)}, headers=BASIC)
    assert resp.status_code == 409  # got past confinement, RTSP server not running


# -- queries ------------------------------------------------------------------

@pytest.mark.parametrize("route", ["/api/daily_summary", "/api/busiest", "/api/nl_search?q=car",
                                   "/api/query_segments?object_type=person", "/api/detections_by_hour"])
def test_archive_dir_outside_the_roots_is_refused(api, tmp_path, monkeypatch, route):
    monkeypatch.setattr(path_safety, "allowed_media_roots", lambda: [tmp_path / "media"])
    sep = "&" if "?" in route else "?"
    resp = api.get(f"{route}{sep}archive_dir={tmp_path}", headers=BASIC)
    assert resp.status_code == 403
    assert str(tmp_path) not in resp.get_data(as_text=True)


def test_query_errors_do_not_leak_exception_text(api, monkeypatch):
    from surveillance.server.routes import queries_bp

    def boom(**kwargs):
        raise RuntimeError("/secret/path/metadata.db is locked")

    monkeypatch.setattr(queries_bp, "query_segments_by_target_count", boom)
    monkeypatch.setattr(queries_bp, "_get_archive_db_path", lambda: Path(__file__))
    resp = api.get("/api/busiest", headers=BASIC)
    assert resp.status_code == 500
    assert "secret" not in resp.get_data(as_text=True)


def test_bad_limit_is_a_400_and_a_negative_limit_is_clamped(api, monkeypatch):
    from surveillance.server.routes import queries_bp
    seen = {}
    monkeypatch.setattr(queries_bp, "_get_archive_db_path", lambda: Path(__file__))
    monkeypatch.setattr(queries_bp, "query_segments_by_target_count",
                        lambda **kw: seen.update(kw) or [])
    assert api.get("/api/busiest?limit=abc", headers=BASIC).status_code == 400
    assert api.get("/api/busiest?limit=-1", headers=BASIC).status_code == 200
    assert seen["limit"] == 1


# -- small route fixes --------------------------------------------------------

def test_consent_must_be_a_real_boolean(api, monkeypatch):
    from surveillance.telemetry import usage_stats
    calls = []
    monkeypatch.setattr(usage_stats, "set_consent", calls.append)
    assert api.post("/api/usage_stats/consent", json={"consent": "false"}, headers=BASIC).status_code == 400
    assert calls == []
    assert api.post("/api/usage_stats/consent", json={"consent": False}, headers=BASIC).status_code == 200
    assert calls == [False]


@pytest.mark.parametrize("ttl", ["abc", -5, 10 ** 9, 0, True, 1.5e99])
def test_token_ttl_never_fails_open(api, ttl):
    assert api.post("/api/auth/tokens", json={"label": "x", "ttl_days": ttl}, headers=BASIC).status_code == 400


def test_token_ttl_of_seven_days_sets_an_expiry(api):
    body = api.post("/api/auth/tokens", json={"label": "x", "ttl_days": 7}, headers=BASIC).get_json()
    assert body.get("expires_at") or body.get("token_info", {}).get("expires_at") or "expires" in str(body)


def test_security_cam_read_hides_phones_folder_and_alerts_from_a_token(api, bearer, tmp_path):
    full = api.get("/api/security-cam", headers=BASIC).get_json()
    limited = api.get("/api/security-cam", headers=bearer).get_json()
    assert {"watch_folder", "phones", "alerts"} <= set(full)
    assert not {"watch_folder", "phones", "alerts"} & set(limited)
    assert {"segment_seconds", "mode", "receiving", "recent"} <= set(limited)


# -- throttle -----------------------------------------------------------------

@pytest.fixture()
def clean_throttle():
    auth._reset_throttle()
    yield
    auth._reset_throttle()


def test_ipv6_addresses_in_one_64_share_a_failure_budget(clean_throttle):
    tripped = [auth._record_failure(f"2001:db8:0:1::{i:x}") for i in range(auth._FAIL_MAX)]
    assert tripped[-1] is True
    assert auth._is_locked_out("2001:db8:0:1:ffff::1")
    assert not auth._is_locked_out("2001:db8:0:2::1")


def test_ipv4_clients_stay_separate(clean_throttle):
    for _ in range(auth._FAIL_MAX):
        auth._record_failure("10.0.0.1")
    assert auth._is_locked_out("10.0.0.1")
    assert not auth._is_locked_out("10.0.0.2")


def test_locked_table_is_capped(clean_throttle):
    for i in range(auth._MAX_TRACKED_IPS + 500):
        ip = f"10.{i // 65536}.{(i // 256) % 256}.{i % 256}"
        for _ in range(auth._FAIL_MAX):
            auth._record_failure(ip)
    assert len(auth._locked_until) <= auth._MAX_TRACKED_IPS


def test_expired_lockouts_are_pruned(clean_throttle):
    for _ in range(auth._FAIL_MAX):
        auth._record_failure("10.9.9.9", now=0.0)
    for _ in range(auth._FAIL_MAX):
        auth._record_failure("10.9.9.8", now=auth._LOCKOUT_S + 1)
    assert list(auth._locked_until) == ["10.9.9.8"]


# -- host, csrf, loopback -----------------------------------------------------

@pytest.mark.parametrize("header", ["127.0.0.1:80@evil.com", "[::1]@evil.com", "a b", "host/evil",
                                    "127.0.0.1:99999999", ""])
def test_host_guard_rejects_malformed_headers(header):
    assert host_guard.is_allowed_host(header, env={}) is False


@pytest.mark.parametrize("header", ["127.0.0.1", "127.0.0.1:5000", "[::1]:5000", "localhost:5000",
                                    "192.168.1.20:5443", "app.localhost"])
def test_host_guard_still_accepts_normal_forms(header):
    assert host_guard.is_allowed_host(header, env={}) is True


def test_csrf_blocks_an_http_origin_against_an_https_request():
    assert csrf.is_cross_origin("http://10.0.0.5:5443", None, "10.0.0.5:5443", "https") is True
    assert csrf.is_cross_origin("https://10.0.0.5:5443", None, "10.0.0.5:5443", "https") is False
    # Behind a TLS-terminating proxy the server sees http while the Origin is https.
    assert csrf.is_cross_origin("https://svcs.example", None, "svcs.example", "http") is False


@pytest.mark.parametrize("addr,expected", [
    ("127.0.0.1", True), ("::1", True), ("::ffff:127.0.0.1", True),
    ("10.0.0.1", False), ("::ffff:10.0.0.1", False), ("", False), (None, False), ("localhost", False),
])
def test_is_loopback_addr(addr, expected):
    assert auth.is_loopback_addr(addr) is expected


# -- input sources ------------------------------------------------------------

@pytest.mark.parametrize("src", [r"\\host\share\a.mp4", "//host/share/a.mp4"])
def test_unc_input_sources_are_refused(src):
    assert path_safety.is_safe_input_source(src)[0] is False


def test_a_hostname_resolving_to_the_metadata_address_is_refused(monkeypatch):
    monkeypatch.setattr(path_safety.socket, "getaddrinfo",
                        lambda *a, **k: [(2, 1, 6, "", ("169.254.169.254", 0))])
    ok, why = path_safety.is_safe_input_source("rtsp://camera.example/stream")
    assert ok is False and why


def test_an_unresolvable_camera_name_is_still_allowed(monkeypatch):
    def fail(*a, **k):
        raise OSError("no such host")
    monkeypatch.setattr(path_safety.socket, "getaddrinfo", fail)
    assert path_safety.is_safe_input_source("rtsp://cam.local/stream")[0] is True


# -- secrets in history, push body, installer ---------------------------------

@pytest.mark.parametrize("src", ["rtsp://admin:pw@192.168.1.5", "rtsp://admin:pw@192.168.1.5:554/",
                                 "http://u:pw@10.0.0.2:8080", "admin:pw@192.168.1.5"])
def test_job_label_never_contains_camera_credentials(src):
    from surveillance.server.services import pipeline_runner
    label = pipeline_runner._job_label(src)
    assert "pw" not in label and "admin:" not in label
    assert "192.168.1.5" in label or "10.0.0.2" in label


def test_ps_quote_doubles_typographic_quotes():
    from surveillance.server.services import update_manager as um
    quoted = um._ps_quote("C:\\Users\\O\u2019Brien\\a'b\u2018c.exe")
    assert quoted == "'C:\\Users\\O\u2019\u2019Brien\\a''b\u2018\u2018c.exe'"


def test_install_refuses_an_installer_swapped_after_verification(tmp_path, monkeypatch):
    from surveillance.server.services import update_manager as um
    installer = tmp_path / "SVCS-Setup.exe"
    installer.write_bytes(b"verified")
    um._set(phase="ready", installer_path=str(installer),
            installer_sha256=hashlib.sha256(b"verified").hexdigest())
    installer.write_bytes(b"swapped")
    monkeypatch.setattr(um.sys, "platform", "win32")
    launched = []
    monkeypatch.setattr(um.subprocess, "Popen", lambda *a, **k: launched.append(a))
    result = um.install_and_restart()
    assert result["ok"] is False and launched == []
    um.reset()


# -- error text ---------------------------------------------------------------

def test_timelapse_failure_does_not_return_ffmpeg_output(api, tmp_path, monkeypatch):
    from surveillance.server.routes import timelapse_bp
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setattr(timelapse_bp, "allowed_media_roots", lambda: [tmp_path])
    monkeypatch.setattr(timelapse_bp, "make_timelapse",
                        lambda *a, **k: (False, f"ffmpeg failed: cannot open {clip}"))
    resp = api.post("/api/timelapse", json={"path": str(clip)}, headers=BASIC)
    assert resp.status_code == 500
    assert str(tmp_path) not in resp.get_data(as_text=True)


def test_rtsp_push_failure_does_not_return_exception_text(api, tmp_path, monkeypatch):
    clip = tmp_path / "ok.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setattr(rtsp_bp, "allowed_media_roots", lambda: [tmp_path])
    monkeypatch.setattr(rtsp_bp._rtsp_mgr, "is_running", lambda: True)

    def boom(*a, **k):
        raise RuntimeError(f"cannot read {clip}")

    monkeypatch.setattr(rtsp_bp._rtsp_mgr, "push", boom)
    resp = api.post("/api/rtsp/push", json={"video_path": str(clip)}, headers=BASIC)
    assert resp.status_code == 500
    assert str(tmp_path) not in resp.get_data(as_text=True)
