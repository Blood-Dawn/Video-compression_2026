"""
tests/security/test_device_token_scope_s09.py

Cleanup review S09: a paired phone's device token must not change where files
go, install an update, drive the RTSP server, change consent, read the webhook
URL or start a timelapse. The dashboard password still can. Also checks the
token mint response is no-store and that timelapses run one at a time.
"""

import base64
import sys
import threading
from pathlib import Path

import pytest
from flask import Flask

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.server.security.auth import install_basic_auth  # noqa: E402
from surveillance.server.routes import timelapse_bp as timelapse_mod  # noqa: E402
from surveillance.server.routes.rtsp_bp import rtsp_bp  # noqa: E402
from surveillance.server.routes.setup_bp import setup_bp  # noqa: E402
from surveillance.server.routes.timelapse_bp import timelapse_bp  # noqa: E402
from surveillance.server.routes.tokens_bp import tokens_bp  # noqa: E402
from surveillance.server.routes.update_bp import update_bp  # noqa: E402
from surveillance.server.routes.usage_bp import usage_bp  # noqa: E402
from surveillance.server.routes.webhook_bp import webhook_bp  # noqa: E402
from surveillance.server.security import device_tokens  # noqa: E402

BASIC = {"Authorization": "Basic " + base64.b64encode(b"admin:secret").decode()}


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(device_tokens, "token_path", lambda: tmp_path / "device_tokens.json")
    app = Flask(__name__)
    for bp in (tokens_bp, setup_bp, update_bp, rtsp_bp, usage_bp, timelapse_bp, webhook_bp):
        app.register_blueprint(bp)
    install_basic_auth(app, "admin", "secret")
    return app.test_client()


@pytest.fixture()
def bearer(api):
    token = api.post("/api/auth/tokens", json={"label": "phone"}, headers=BASIC).get_json()["token"]
    return {"Authorization": "Bearer " + token}


@pytest.mark.parametrize("method,url", [
    ("POST", "/api/setup/choose"),
    ("POST", "/api/update/download"),
    ("POST", "/api/update/install"),
    ("POST", "/api/rtsp/download"),
    ("POST", "/api/rtsp/start"),
    ("POST", "/api/rtsp/stop"),
    ("POST", "/api/rtsp/push"),
    ("POST", "/api/rtsp/stop_push"),
    ("POST", "/api/usage_stats/consent"),
    ("POST", "/api/timelapse"),
    ("GET", "/api/webhook/config"),
])
def test_device_tokens_are_refused(api, bearer, method, url):
    resp = api.open(url, method=method, json={}, headers=bearer)
    assert resp.status_code == 403
    assert "dashboard password" in resp.get_json()["error"]


def test_the_password_still_reaches_those_routes(api):
    assert api.post("/api/usage_stats/consent", json={}, headers=BASIC).status_code == 400
    assert api.post("/api/setup/choose", json={}, headers=BASIC).status_code == 400
    assert api.get("/api/webhook/config", headers=BASIC).status_code == 200


def test_phone_routes_still_accept_the_token(api, bearer):
    assert api.get("/api/setup/state", headers=bearer).status_code == 200


def test_token_mint_response_is_not_cached(api):
    resp = api.post("/api/auth/tokens", json={"label": "x"}, headers=BASIC)
    assert resp.status_code == 201
    assert resp.headers["Cache-Control"] == "no-store"


def test_timelapses_run_one_at_a_time(api, tmp_path, monkeypatch):
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setattr(timelapse_mod, "allowed_media_roots", lambda: [tmp_path])
    entered, gate = threading.Event(), threading.Event()

    def slow(src, out, speed):
        entered.set()
        gate.wait(5)
        return True, str(out)

    monkeypatch.setattr(timelapse_mod, "make_timelapse", slow)
    first = {}
    t = threading.Thread(target=lambda: first.setdefault(
        "r", api.post("/api/timelapse", json={"path": str(clip)}, headers=BASIC)))
    t.start()
    assert entered.wait(5)
    busy = api.post("/api/timelapse", json={"path": str(clip)}, headers=BASIC)
    gate.set()
    t.join(5)
    assert busy.status_code == 409
    assert first["r"].status_code == 200
    assert api.post("/api/timelapse", json={"path": str(clip)}, headers=BASIC).status_code == 200
