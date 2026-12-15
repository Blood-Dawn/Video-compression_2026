"""Plain HTTP stays on this computer; the network gets HTTPS only.

The dashboard login is HTTP Basic Auth, so on plain HTTP the password crosses
the network readable on every request. A network bind (the default --host
0.0.0.0) therefore keeps the plain HTTP listener on 127.0.0.1 and leaves the
network to the HTTPS listener the phone pairs with. --http-on-network (or
SVCS_HTTP_ON_NETWORK=1) restores the old behavior for Docker port mappings.

Author: Bloodawn (KheivenD), 2026-12-15 (HTTP local, HTTPS on network).
"""

import sys

import pytest

try:
    from gui.auth import plain_http_host
except ModuleNotFoundError:  # pragma: no cover - import path shim
    from src.gui.auth import plain_http_host


# ── the pure decision ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.20", "100.64.0.7", "example.com"])
def test_network_bind_keeps_http_on_loopback(host):
    assert plain_http_host(host) == "127.0.0.1"


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "127.0.0.5"])
def test_loopback_bind_is_unchanged(host):
    assert plain_http_host(host) == host


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.20"])
def test_opt_out_serves_http_on_the_requested_host(host):
    assert plain_http_host(host, http_on_network=True) == host


# ── run_gui wiring ───────────────────────────────────────────────────────────

def _run_main(monkeypatch, argv, https_info):
    """Run run_gui.main() with a fake app; return (http host, https host)."""
    monkeypatch.setenv("SVCS_EDITION", "server")
    monkeypatch.setenv("SVCS_DASHBOARD_USER", "admin")
    monkeypatch.setenv("SVCS_DASHBOARD_PASSWORD", "a-long-test-password-123")
    monkeypatch.setattr(sys, "argv", ["run_gui.py", *argv, "--no-browser", "--no-sync"])

    import run_gui
    captured = {}

    class _FakeApp:
        def run(self, host=None, port=None, **kw):
            captured["http"] = host

    monkeypatch.setattr(run_gui, "_ensure_extras_installed", lambda *a, **k: None)
    import gui.app
    monkeypatch.setattr(gui.app, "create_app", lambda: _FakeApp())
    import gui.auth
    monkeypatch.setattr(gui.auth, "install_basic_auth", lambda *a, **k: None)
    from src.gui import tls_cert

    def _fake_https(app, host, port=None):
        captured["https"] = host
        return https_info
    monkeypatch.setattr(tls_cert, "start_https_listener", _fake_https)

    run_gui.main()
    return captured.get("http"), captured.get("https")


_TLS = {"port": 5443, "fingerprint": "ab" * 32}


def test_default_network_bind_serves_https_on_network_and_http_locally(monkeypatch):
    monkeypatch.delenv("SVCS_HTTP_ON_NETWORK", raising=False)
    http, https = _run_main(monkeypatch, ["--host", "0.0.0.0"], _TLS)
    assert https == "0.0.0.0"
    assert http == "127.0.0.1"


def test_http_stays_local_even_when_https_fails(monkeypatch, capsys):
    monkeypatch.delenv("SVCS_HTTP_ON_NETWORK", raising=False)
    http, _ = _run_main(monkeypatch, ["--host", "0.0.0.0"], None)
    assert http == "127.0.0.1"
    assert "--http-on-network" in capsys.readouterr().out


def test_flag_restores_http_on_network(monkeypatch):
    monkeypatch.delenv("SVCS_HTTP_ON_NETWORK", raising=False)
    http, https = _run_main(monkeypatch, ["--host", "0.0.0.0", "--http-on-network"], _TLS)
    assert (http, https) == ("0.0.0.0", "0.0.0.0")


def test_env_var_restores_http_on_network(monkeypatch):
    monkeypatch.setenv("SVCS_HTTP_ON_NETWORK", "1")
    http, _ = _run_main(monkeypatch, ["--host", "0.0.0.0"], _TLS)
    assert http == "0.0.0.0"


def test_localhost_bind_is_unchanged(monkeypatch):
    monkeypatch.delenv("SVCS_HTTP_ON_NETWORK", raising=False)
    http, https = _run_main(monkeypatch, ["--host", "127.0.0.1"], _TLS)
    assert (http, https) == ("127.0.0.1", "127.0.0.1")
