"""
tests/security/test_library_destructive_confinement.py

Cleanup review S08-010, S08-011, S34-026, S10-044:
  * delete, restore and purge only touch videos inside the media folders; the
    client's "folder" no longer widens that, and "/" never counts
  * a device token cannot delete, restore or purge
  * reads never accept a filesystem root as the browsing folder
  * listing never moves the remembered library folder; a phone cannot move it
  * the HLS folder helper refuses camera ids that escape the hls folder
"""

import json
import sys
from pathlib import Path

import pytest
from flask import Flask, g

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.server.routes import library_bp as lib  # noqa: E402
from surveillance.server.services.hls_runner import _hls_dir_for  # noqa: E402


@pytest.fixture()
def env(tmp_path, monkeypatch):
    roots = tmp_path / "media"
    outside = tmp_path / "elsewhere"
    roots.mkdir()
    outside.mkdir()
    monkeypatch.setattr(lib._ps, "allowed_media_roots", lambda: [roots])
    monkeypatch.setattr(lib._cidx, "prune_missing", lambda *a, **k: 0)
    remembered = []
    import surveillance.server.services.gui_state_persist as gsp
    monkeypatch.setattr(gsp, "set_library_folder", remembered.append)
    lib._reset_library_cache()
    scheme = {"value": None}
    app = Flask(__name__)
    app.register_blueprint(lib.library_bp)

    @app.before_request
    def _scheme():
        if scheme["value"]:
            g.svcs_auth_scheme = scheme["value"]

    return app.test_client(), roots, outside, scheme, remembered


def _post(client, url, body):
    return client.post(url, data=json.dumps(body), content_type="application/json")


def test_delete_ignores_a_client_folder_outside_the_media_folders(env):
    client, _, outside, _, _ = env
    victim = outside / "original.mp4"
    victim.write_bytes(b"x")
    r = _post(client, "/api/library/delete", {"paths": [str(victim)], "folder": str(outside)})
    assert r.status_code == 400
    assert victim.exists() and not (outside / lib.TRASH_DIRNAME).exists()


def test_purge_and_restore_ignore_a_client_folder_outside_the_media_folders(env):
    client, _, outside, _, _ = env
    trash = outside / lib.TRASH_DIRNAME
    trash.mkdir()
    victim = trash / "original.mp4"
    victim.write_bytes(b"x")
    for url in ("/api/library/trash/purge", "/api/library/trash/restore"):
        r = _post(client, url, {"paths": [str(victim)], "folder": str(outside), "confirm": True})
        assert r.status_code == 400
        assert victim.exists()


def test_delete_still_works_inside_the_media_folders(env):
    client, roots, _, _, _ = env
    v = roots / "a.mp4"
    v.write_bytes(b"x")
    r = _post(client, "/api/library/delete", {"paths": [str(v)], "folder": str(roots)})
    assert r.status_code == 200 and not v.exists()


def test_a_media_root_that_is_the_filesystem_root_does_not_count(env, monkeypatch, tmp_path):
    client, _, outside, _, _ = env
    monkeypatch.setattr(lib._ps, "allowed_media_roots", lambda: [Path(tmp_path.anchor)])
    victim = outside / "original.mp4"
    victim.write_bytes(b"x")
    r = _post(client, "/api/library/delete", {"paths": [str(victim)]})
    assert r.status_code == 400 and victim.exists()


@pytest.mark.parametrize("url", ["/api/library/delete", "/api/library/trash/restore",
                                 "/api/library/trash/purge"])
def test_device_tokens_cannot_delete(env, url):
    client, roots, _, scheme, _ = env
    v = roots / "a.mp4"
    v.write_bytes(b"x")
    scheme["value"] = "bearer"
    r = _post(client, url, {"paths": [str(v)], "confirm": True})
    assert r.status_code == 403
    assert v.exists()


def test_reads_never_take_the_filesystem_root_as_the_browsing_folder(env):
    client, _, outside, _, _ = env
    v = outside / "private.mp4"
    v.write_bytes(b"x")
    anchor = outside.anchor
    assert client.get("/api/library/file", query_string={"path": str(v), "folder": anchor}).status_code == 400
    # A normal folder the client is browsing still works for reads.
    assert client.get("/api/library/file", query_string={"path": str(v), "folder": str(outside)}).status_code == 200


def test_listing_a_folder_never_moves_the_remembered_library(env):
    client, _, outside, scheme, remembered = env
    for who in ("bearer", None):
        scheme["value"] = who
        client.get("/api/library/videos", query_string={"folder": str(outside)})
    assert remembered == []


def test_a_phone_cannot_move_the_desktop_library(env):
    client, roots, _, scheme, remembered = env
    scheme["value"] = "bearer"
    r = _post(client, "/api/library/folder", {"folder": str(roots)})
    assert r.status_code == 403
    assert remembered == []
    scheme["value"] = None
    r = _post(client, "/api/library/folder", {"folder": str(roots)})
    assert r.status_code == 200
    assert remembered == [str(roots.resolve())]


def test_the_filesystem_root_is_never_remembered(env, tmp_path):
    client, _, _, _, remembered = env
    r = _post(client, "/api/library/folder", {"folder": tmp_path.anchor})
    assert r.status_code == 400
    assert remembered == []


@pytest.mark.parametrize("cam", ["../../x", "..", "/etc", "a/b", "", "x" * 65, "cam 1"])
def test_hls_folder_refuses_ids_that_escape(tmp_path, cam):
    with pytest.raises(ValueError):
        _hls_dir_for(cam, str(tmp_path))


def test_hls_folder_for_a_normal_id(tmp_path):
    assert _hls_dir_for("cam_00", str(tmp_path)) == (tmp_path / "hls" / "cam_00").resolve()
