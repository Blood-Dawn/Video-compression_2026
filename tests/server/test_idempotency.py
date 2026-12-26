"""Idempotency-Key handling and the Library BlurHash placeholder."""

import numpy as np
import pytest
from flask import Flask, jsonify

from surveillance.server.services import blurhash, idempotency


@pytest.fixture()
def app():
    idempotency.reset()
    app = Flask(__name__)
    app.calls = 0

    @app.route("/go", methods=["POST"])
    @idempotency.idempotent
    def go():
        from flask import request
        app.calls += 1
        if request.args.get("fail"):
            return jsonify({"error": "no"}), 500
        return jsonify({"call": app.calls})

    return app


def _post(app, key=None, body=b"{}", url="/go", auth=None):
    headers = {}
    if key:
        headers["Idempotency-Key"] = key
    if auth:
        headers["Authorization"] = auth
    return app.test_client().post(url, data=body, headers=headers)


def test_same_key_runs_once_and_replays(app):
    first = _post(app, "key-00000001")
    again = _post(app, "key-00000001")
    assert app.calls == 1
    assert again.get_json() == first.get_json()
    assert again.headers["Idempotent-Replay"] == "true"


def test_without_a_key_nothing_changes(app):
    _post(app)
    _post(app)
    assert app.calls == 2


def test_key_reused_with_another_body_is_refused(app):
    _post(app, "key-00000002", b'{"a":1}')
    assert _post(app, "key-00000002", b'{"a":2}').status_code == 422
    assert app.calls == 1


def test_failures_are_not_saved(app):
    _post(app, "key-00000003", url="/go?fail=1")
    _post(app, "key-00000003", url="/go?fail=1")
    assert app.calls == 2


def test_another_caller_does_not_get_my_answer(app):
    _post(app, "key-00000004", auth="Bearer one")
    _post(app, "key-00000004", auth="Bearer two")
    assert app.calls == 2


@pytest.mark.parametrize("url", ["/api/start", "/api/autocompress/start",
                                 "/api/library/delete", "/api/library/trash/restore"])
def test_routes_are_wrapped(url):
    from surveillance.server.app import app as real
    rule = next(r for r in real.url_map.iter_rules() if r.rule == url)
    view = real.view_functions[rule.endpoint]
    seen = []
    while view is not None:
        seen.append(view.__code__.co_filename)
        view = getattr(view, "__wrapped__", None)
    assert any(f.endswith("idempotency.py") for f in seen)


def test_blurhash_of_a_flat_colour():
    img = np.zeros((18, 32, 3), np.uint8)
    img[:] = (200, 40, 40)
    h = blurhash.encode(img)
    assert len(h) == 28
    value = 0
    for c in h[2:6]:
        value = value * 83 + blurhash._ALPHABET.index(c)
    assert (value >> 16, (value >> 8) & 255, value & 255) == (200, 40, 40)


def test_blurhash_sidecar_roundtrip(tmp_path):
    cv2 = pytest.importorskip("cv2")
    thumb = tmp_path / "a.jpg"
    cv2.imwrite(str(thumb), np.full((180, 320, 3), 90, np.uint8))
    assert blurhash.read_for(thumb) is None
    blurhash.write_for(thumb)
    assert len(blurhash.read_for(thumb)) == 28
