"""
A paired phone (device token) is limited to the media folders. These cover the
routes that let it read or widen past them.
"""
import pytest
from flask import Flask, g

from surveillance.server.security.auth import SCHEME_BASIC, SCHEME_BEARER
from surveillance.server.routes.demo_bp import demo_bp
from surveillance.server.routes.encryption_bp import encryption_bp
from surveillance.server.routes.files_bp import files_bp
from surveillance.server.routes.hls_bp import hls_bp
from surveillance.server.routes.pipeline_bp import _parse_input_source, pipeline_bp
from surveillance.server.routes.presets_bp import presets_bp


def _client(scheme):
    app = Flask(__name__)
    app.before_request(lambda: setattr(g, "svcs_auth_scheme", scheme))
    for bp in (demo_bp, encryption_bp, files_bp, hls_bp, pipeline_bp, presets_bp):
        app.register_blueprint(bp)
    return app.test_client()


# The phone app calls none of these.
PASSWORD_ONLY = [
    "/api/demo", "/api/encrypt", "/api/open_folder", "/api/config/import",
    "/api/segments/clear", "/api/segments/hide_one", "/api/segments/cleanup_missing",
]


@pytest.mark.parametrize("url", PASSWORD_ONLY)
def test_device_token_is_refused(url):
    resp = _client(SCHEME_BEARER).post(url, json={})
    assert resp.status_code == 403, (url, resp.status_code)


# These two act on the real metadata database when allowed, so only the
# refusal is exercised for them.
_CHANGES_DATA = {"/api/segments/clear", "/api/segments/cleanup_missing"}


@pytest.mark.parametrize("url", [u for u in PASSWORD_ONLY if u not in _CHANGES_DATA])
def test_password_is_not_refused(url):
    # An empty body: each route answers for itself, never with 403.
    assert _client(SCHEME_BASIC).post(url, json={}).status_code != 403


def _outside(tmp_path, monkeypatch):
    """A video that exists but is outside every media folder."""
    from surveillance.server.security import path_safety
    media = tmp_path / "media"
    media.mkdir()
    (media / "in.mp4").write_bytes(b"x")
    secret = tmp_path / "private.mp4"
    secret.write_bytes(b"x")
    monkeypatch.setattr(path_safety, "allowed_media_roots", lambda: [media])
    from surveillance.server.routes import hls_bp as hls, pipeline_bp as pipe
    monkeypatch.setattr(hls, "allowed_media_roots", lambda: [media])
    monkeypatch.setattr(pipe, "allowed_media_roots", lambda: [media])
    return media, secret


@pytest.mark.parametrize("url", ["/api/start", "/api/hls/start"])
def test_device_token_cannot_open_a_file_outside_the_media_folders(url, tmp_path, monkeypatch):
    media, secret = _outside(tmp_path, monkeypatch)
    resp = _client(SCHEME_BEARER).post(
        url, json={"input_source": str(secret), "output_dir": str(media)})
    assert resp.status_code == 400
    assert "media folders" in resp.get_json()["error"]


def test_device_token_keeps_cameras_streams_and_library_files(tmp_path, monkeypatch):
    media, _secret = _outside(tmp_path, monkeypatch)
    app = Flask(__name__)
    with app.test_request_context():
        g.svcs_auth_scheme = SCHEME_BEARER
        assert _parse_input_source({"input_source": "0"}) == (0, None)
        url = "rtsp://192.168.1.50:554/stream1"
        assert _parse_input_source({"input_source": url}) == (url, None)
        inside, err = _parse_input_source({"input_source": str(media / "in.mp4")})
        assert err is None and inside.endswith("in.mp4")
