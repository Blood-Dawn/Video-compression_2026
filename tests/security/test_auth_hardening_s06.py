"""
tests/security/test_auth_hardening_s06.py

Cleanup review S06: loopback detection, Host allow-list (DNS rebinding),
Content-Security-Policy directives and the TLS private key's permissions.
"""

import os
import socket
import stat
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.server.security import host_guard, tls_cert  # noqa: E402
from surveillance.server.security.auth import AuthConfigError, decide_auth, is_localhost  # noqa: E402


@pytest.mark.parametrize("host", ["", "127.example.com", "127.0.0.1.nip.io"])
def test_names_that_only_look_like_loopback_are_not_loopback(host):
    assert not is_localhost(host)


def test_an_all_interface_bind_needs_a_password():
    with pytest.raises(AuthConfigError):
        decide_auth("", env={})


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv(host_guard.ENV_ALLOWED_HOSTS, raising=False)
    from surveillance.server.app import app
    return app.test_client()


def test_a_rebound_dns_name_is_refused(client):
    # Origin and Host match, so the CSRF guard alone would let this through.
    resp = client.post("/api/push/config", json={},
                       headers={"Host": "attacker.example:5000",
                                "Origin": "http://attacker.example:5000"})
    assert resp.status_code == 400
    assert client.get("/api/status", headers={"Host": "evil.example"}).status_code == 400


@pytest.mark.parametrize("host", ["localhost:5000", "127.0.0.1:5000", "[::1]:5443",
                                  "192.168.1.20:5443", "app.localhost"])
def test_loopback_and_ip_hosts_still_work(client, host):
    assert client.get("/api/status", headers={"Host": host}).status_code == 200


def test_this_machines_own_name_is_accepted(client):
    name = socket.gethostname()
    assert client.get("/api/status", headers={"Host": f"{name}:5443"}).status_code == 200


def test_a_custom_name_can_be_allowed_by_env(client, monkeypatch):
    monkeypatch.setenv(host_guard.ENV_ALLOWED_HOSTS, "nas.home, cams.example")
    assert client.get("/api/status", headers={"Host": "cams.example"}).status_code == 200
    assert client.get("/api/status", headers={"Host": "other.example"}).status_code == 400


def test_csp_blocks_plugins_base_tags_and_foreign_form_posts(client):
    csp = client.get("/").headers["Content-Security-Policy"]
    for directive in ("object-src 'none'", "base-uri 'none'",
                      "form-action 'self'", "frame-ancestors 'none'"):
        assert directive in csp


def _no_chmod(*_a, **_k):
    raise OSError("chmod refused")


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_tls_key_is_created_0600_even_if_chmod_fails(tmp_path, monkeypatch):
    # The old code wrote the key with the umask default and then tried chmod;
    # when chmod failed the key stayed readable by every local user.
    monkeypatch.setattr(os, "chmod", _no_chmod)
    old = os.umask(0o022)
    try:
        _, key, _ = tls_cert.ensure_cert(tmp_path)
    finally:
        os.umask(old)
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert not list(tmp_path.glob("*.tmp"))
