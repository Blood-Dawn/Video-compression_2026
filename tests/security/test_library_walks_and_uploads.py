"""Library walks are bounded, broad folders never become media roots, uploads are checked.

Covers cleanup findings S08-011 (listing persisted state), S08-012 (unbounded
walks under one global lock), S11-027 (drive or home folder as a media root)
and S07-031 (playlist uploads and the same-name upload race).
"""
import io
import sys
import threading
import time
from pathlib import Path

import pytest
from flask import Flask

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.server.routes import library_bp as lib  # noqa: E402
from surveillance.server.security import path_safety as ps  # noqa: E402


@pytest.fixture
def lib_client(tmp_path, monkeypatch):
    monkeypatch.setattr(lib._ps, "allowed_media_roots", lambda: [tmp_path])
    monkeypatch.setattr(lib._cidx, "prune_missing", lambda *a, **k: 0)
    remembered = []
    import surveillance.server.services.gui_state_persist as gsp
    monkeypatch.setattr(gsp, "set_library_folder", remembered.append)
    lib._reset_library_cache()
    app = Flask(__name__)
    app.register_blueprint(lib.library_bp)
    return app.test_client(), remembered


# -- S08-011: listing is read-only --------------------------------------------


def test_listing_does_not_persist_the_folder(lib_client, tmp_path):
    client, remembered = lib_client
    (tmp_path / "a.mp4").write_bytes(b"")
    r = client.get("/api/library/videos", query_string={"folder": str(tmp_path)})
    assert r.status_code == 200
    assert remembered == []


def test_remembering_is_an_explicit_post(lib_client, tmp_path):
    client, remembered = lib_client
    lib_dir = tmp_path / "media" / "cams"
    lib_dir.mkdir(parents=True)
    r = client.post("/api/library/folder", json={"folder": str(lib_dir)})
    assert r.status_code == 200
    assert remembered == [str(lib_dir.resolve())]


@pytest.mark.parametrize("body", [{}, {"folder": ""}, {"folder": 5}])
def test_remember_needs_a_folder(lib_client, body):
    client, remembered = lib_client
    assert client.post("/api/library/folder", json=body).status_code == 400
    assert remembered == []


def test_remember_refuses_the_home_folder(lib_client):
    client, remembered = lib_client
    r = client.post("/api/library/folder", json={"folder": str(Path.home())})
    assert r.status_code in (400, 404)
    assert remembered == []


# -- S08-012: bounded walks, per-folder locks ----------------------------------


def test_walk_stops_at_the_folder_budget(tmp_path, monkeypatch):
    root = tmp_path / "wide"
    for i in range(40):
        d = root / f"d{i:02d}"
        d.mkdir(parents=True)
        (d / "x.mp4").write_bytes(b"")
    monkeypatch.setattr(lib, "_LIB_MAX_DIRS", 10)
    monkeypatch.setattr(lib._cidx, "prune_missing", lambda *a, **k: 0)
    built = lib._walk_and_classify(root, True)
    assert built["truncated"] is True
    assert len(built["items"]) < 40


def test_walk_stops_at_the_time_budget(tmp_path, monkeypatch):
    root = tmp_path / "deep"
    for i in range(5):
        (root / f"d{i}").mkdir(parents=True)
    monkeypatch.setattr(lib, "_LIB_MAX_WALK_S", -1.0)
    built = lib._walk_and_classify(root, True)
    assert built["truncated"] is True
    assert built["items"] == []


def test_a_slow_walk_does_not_block_another_folder(tmp_path, monkeypatch):
    slow_dir = tmp_path / "slow"
    fast_dir = tmp_path / "fast"
    slow_dir.mkdir()
    fast_dir.mkdir()
    real = lib._walk_and_classify
    started = threading.Event()
    release = threading.Event()

    def walk(folder, recursive):
        if folder == slow_dir:
            started.set()
            release.wait(5)
        return real(folder, recursive)

    monkeypatch.setattr(lib, "_walk_and_classify", walk)
    lib._reset_library_cache()
    t = threading.Thread(target=lib._cached_listing, args=(slow_dir, True))
    t.start()
    try:
        assert started.wait(5)
        t0 = time.monotonic()
        lib._cached_listing(fast_dir, True)
        assert time.monotonic() - t0 < 1.0
    finally:
        release.set()
        t.join(5)


def test_concurrent_requests_for_one_folder_walk_it_once(tmp_path, monkeypatch):
    folder = tmp_path / "same"
    folder.mkdir()
    calls = []
    real = lib._walk_and_classify

    def walk(f, r):
        calls.append(f)
        time.sleep(0.2)
        return real(f, r)

    monkeypatch.setattr(lib, "_walk_and_classify", walk)
    lib._reset_library_cache()
    threads = [threading.Thread(target=lib._cached_listing, args=(folder, True))
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(calls) == 1


def test_trash_search_has_a_depth_limit(tmp_path):
    deep = tmp_path
    for i in range(8):
        deep = deep / f"l{i}"
    (deep / lib.TRASH_DIRNAME).mkdir(parents=True)
    shallow = tmp_path / "l0" / lib.TRASH_DIRNAME
    shallow.mkdir()
    found = lib._find_trash_dirs(tmp_path)
    assert shallow in found
    assert (deep / lib.TRASH_DIRNAME) not in found


# -- S11-027: broad folders are never media roots ------------------------------


@pytest.mark.parametrize("make", [
    lambda tmp: Path(tmp.anchor),
    lambda tmp: Path(tmp.anchor) / Path(tmp).parts[1],
    lambda tmp: Path.home(),
])
def test_broad_folders_are_too_broad(tmp_path, make):
    assert ps.is_too_broad_root(make(tmp_path)) is True


def test_a_normal_media_folder_is_fine(tmp_path):
    assert ps.is_too_broad_root(tmp_path / "videos") is False


def test_a_broad_output_dir_setting_is_not_trusted():
    from surveillance.server import state
    with state._state_lock:
        cfg = state._status.setdefault("config", {})
        saved = cfg.get("output_dir")
        cfg["output_dir"] = str(Path.home())
    try:
        roots = [str(r) for r in ps.allowed_media_roots()]
        assert str(Path.home().resolve()) not in roots
        assert str(Path(Path.home().anchor).resolve()) not in roots
    finally:
        with state._state_lock:
            if saved is None:
                cfg.pop("output_dir", None)
            else:
                cfg["output_dir"] = saved


# -- S07-031: upload content and name races ------------------------------------


@pytest.mark.parametrize("head", [
    b"#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n",
    b"\xef\xbb\xbf#EXTM3U\n",
    b"ffconcat version 1.0\nfile '/etc/shadow'\n",
    b"  <?xml version='1.0'?><smil>",
])
def test_playlists_are_recognised(head):
    assert ps.looks_like_text_playlist(head) is True


def test_real_containers_are_not_playlists():
    assert ps.looks_like_text_playlist(b"\x00\x00\x00\x18ftypmp42") is False
    assert ps.looks_like_text_playlist(b"\x1a\x45\xdf\xa3") is False
    assert ps.looks_like_text_playlist(b"RIFF\x00\x00\x00\x00AVI ") is False


def test_claim_unique_path_never_hands_out_a_name_twice(tmp_path):
    got = []
    lock = threading.Lock()

    def claim():
        p = ps.claim_unique_path(tmp_path, "clip", ".mp4")
        with lock:
            got.append(p)

    threads = [threading.Thread(target=claim) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(got)) == 20
    assert all(p.exists() for p in got)


@pytest.fixture
def upload_client(tmp_path, monkeypatch):
    from surveillance.server.routes import files_bp
    up = tmp_path / "uploads"
    up.mkdir()
    monkeypatch.setattr(files_bp, "_upload_dir", lambda: up)
    app = Flask(__name__)
    app.register_blueprint(files_bp.files_bp)
    return app.test_client(), up


def test_upload_refuses_a_playlist_named_mp4(upload_client):
    upload_client, up = upload_client
    data = {"file": (io.BytesIO(b"#EXTM3U\nfile:///etc/passwd\n"), "cam.mp4")}
    r = upload_client.post("/api/upload", data=data, content_type="multipart/form-data")
    assert r.status_code == 400
    assert list(up.iterdir()) == []


def test_same_name_uploads_get_distinct_files(upload_client):
    upload_client, up = upload_client
    names = set()
    for payload in (b"\x00\x00\x00\x18ftypmp42one", b"\x00\x00\x00\x18ftypmp42two"):
        data = {"file": (io.BytesIO(payload), "cam.mp4")}
        r = upload_client.post("/api/upload", data=data, content_type="multipart/form-data")
        assert r.status_code == 200, r.get_json()
        names.add(r.get_json()["filename"])
    assert names == {"cam.mp4", "cam_1.mp4"}
    assert (up / "cam.mp4").read_bytes().endswith(b"one")
