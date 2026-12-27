"""The Frigate import, against a fake Frigate on a real local socket."""
import importlib.util
import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from surveillance.server.services import frigate_bridge as fb
from surveillance.server.services.frigate_client import FrigateClient, FrigateError

NOW = 1_800_000_000.0


class FakeFrigate(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", headers=()):
        self.send_response(code)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if sent == {"user": "viewer", "password": "pw"}:
            self._send(200, b"{}", [("Set-Cookie", "frigate_token=ok; Path=/")])
        else:
            self._send(401)

    def do_GET(self):
        frigate, url = self.server, urlsplit(self.path)
        frigate.asked.append(self.path)
        if frigate.locked and "frigate_token=ok" not in (self.headers["Cookie"] or ""):
            return self._send(401)
        if url.path == "/api/review":
            # Like Frigate 0.18: newest first, no sort option, limit cuts the old ones.
            query = parse_qs(url.query)
            after = float(query["after"][0])
            items = [r for r in frigate.reviews
                     if r["end_time"] is None or r["end_time"] > after]
            items.sort(key=lambda r: r["start_time"], reverse=True)
            items = items[:int(query["limit"][0])] if "limit" in query else items
            return self._send(200, json.dumps(items).encode())
        if url.path == "/api/exports":
            return self._send(200, json.dumps(frigate.exports).encode())
        if url.path in frigate.broken:
            return self._send(400)
        if url.path.endswith("clip.mp4") or url.path.startswith("/exports/"):
            return self._send(200, frigate.video)
        self._send(404)


@pytest.fixture
def frigate():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeFrigate)
    server.reviews, server.exports, server.asked = [], [], []
    server.broken, server.locked, server.video = set(), False, b"video" * 100
    server.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def review(ident, start, end, camera="front"):
    return {"id": ident, "camera": camera, "start_time": start, "end_time": end}


def make(tmp_path, frigate, on_index=lambda path: True, on_compress=lambda path: None,
         clock=lambda: NOW, **settings):
    settings = fb.Settings(url=frigate.url, **settings)
    client = FrigateClient(settings.url, settings.user, settings.password)
    return fb.Bridge(settings, tmp_path, client, on_index, on_compress, clock=clock)


def clips(tmp_path):
    return sorted((tmp_path / "frigate").rglob("*.mp4"))


def fetched(frigate, part="clip.mp4"):
    return [path for path in frigate.asked if part in path]


def test_nothing_runs_without_an_address():
    assert fb.Settings.from_env({}) is None
    assert fb.start_if_configured() is False


def test_settings_from_the_environment():
    settings = fb.Settings.from_env({
        "SVCS_FRIGATE_URL": "http://frigate:5000", "SVCS_FRIGATE_CAMERAS": "a, b",
        "SVCS_FRIGATE_COMPRESS": "true", "SVCS_FRIGATE_KEEP_DAYS": "nonsense",
        "SVCS_FRIGATE_VERIFY_TLS": "false"})
    assert (settings.cameras, settings.compress, settings.keep_days) == ("a,b", True, 30)
    assert settings.verify_tls is False and settings.exports is True


def test_only_web_addresses_are_accepted():
    with pytest.raises(ValueError):
        FrigateClient("file:///etc/passwd")


def test_finished_reviews_are_fetched_indexed_and_not_fetched_twice(tmp_path, frigate):
    frigate.reviews = [review("1.0-abc", NOW - 100, NOW - 80),
                       review("2.0-def", NOW - 50, None)]
    seen = []
    bridge = make(tmp_path, frigate, on_index=lambda path: seen.append(path) or True)
    bridge.run_once()
    bridge.run_once()
    assert len(clips(tmp_path)) == 1 and seen == clips(tmp_path)
    assert fetched(frigate) == [f"/api/front/start/{NOW - 102:.3f}/end/{NOW - 78:.3f}/clip.mp4"]

    # The open item ends, and a restart remembers what is already here.
    frigate.reviews[1]["end_time"] = NOW - 20
    make(tmp_path, frigate).run_once()
    assert len(clips(tmp_path)) == 2 and len(fetched(frigate)) == 2


def test_a_very_long_item_is_cut_to_fifteen_minutes(tmp_path, frigate):
    frigate.reviews = [review("1.0-abc", NOW - 7200, NOW - 10)]
    make(tmp_path, frigate).run_once()
    start = NOW - 7202
    assert fetched(frigate) == [f"/api/front/start/{start:.3f}/end/{start + 900:.3f}/clip.mp4"]


def test_a_hostile_camera_name_stays_inside_the_folder(tmp_path, frigate):
    frigate.reviews = [review("1.0-abc", NOW - 100, NOW - 80, camera="../../etc")]
    make(tmp_path, frigate).run_once()
    assert [clip.parent.parent for clip in clips(tmp_path)] == [tmp_path / "frigate"]


def test_a_failed_clip_is_retried_three_times_then_left(tmp_path, frigate):
    frigate.reviews = [review("1.0-abc", NOW - 100, NOW - 80)]
    frigate.broken = {f"/api/front/start/{NOW - 102:.3f}/end/{NOW - 78:.3f}/clip.mp4"}
    bridge = make(tmp_path, frigate)
    for _ in range(5):
        bridge.run_once()
    assert len(fetched(frigate)) == 3
    assert bridge.since == NOW - 80 and not clips(tmp_path)


def test_login_is_used_when_frigate_asks(tmp_path, frigate):
    frigate.locked = True
    frigate.reviews = [review("1.0-abc", NOW - 100, NOW - 80)]
    make(tmp_path, frigate, user="viewer", password="pw").run_once()
    assert len(clips(tmp_path)) == 1


def test_a_wrong_password_is_an_error(tmp_path, frigate):
    frigate.locked = True
    with pytest.raises(FrigateError):
        make(tmp_path, frigate, user="viewer", password="no").run_once()


def test_exports_are_copied_once(tmp_path, frigate):
    export = {"camera": "front", "date": NOW - 60, "in_progress": False}
    frigate.exports = [
        {**export, "id": "e1", "video_path": "/media/frigate/exports/front_e1.mp4"},
        {**export, "id": "e2", "video_path": "/media/frigate/exports/front_e2.mp4",
         "in_progress": True}]
    bridge = make(tmp_path, frigate)
    bridge.run_once()
    bridge.run_once()
    assert fetched(frigate, "/exports/") == ["/exports/front_e1.mp4"]


def test_a_large_backlog_is_not_cut_short(tmp_path, frigate):
    frigate.reviews = [review(f"{n}.0-x{n:04d}", NOW - 3000 + n * 10, NOW - 2995 + n * 10)
                       for n in range(250)]
    make(tmp_path, frigate).run_once()
    assert len(clips(tmp_path)) == 250


def test_a_new_export_of_old_footage_is_copied_once(tmp_path, frigate):
    old = {"camera": "front", "in_progress": False, "date": NOW - 30 * 86400}
    frigate.exports = [{**old, "id": "before", "video_path": "/x/before.mp4"}]
    now = [NOW]
    bridge = make(tmp_path, frigate, clock=lambda: now[0], keep_days=2)
    bridge.run_once()
    assert not clips(tmp_path)          # older than the first look back

    frigate.exports.append({**old, "id": "after", "video_path": "/x/after.mp4"})
    bridge.run_once()
    bridge.run_once()
    assert len(clips(tmp_path)) == 1 and fetched(frigate, "/exports/") == ["/exports/after.mp4"]

    # Its copy expires by when SVCS made it, and it is not fetched a second time.
    now[0] += 5 * 86400
    frigate.reviews = [review("2.0-def", now[0] - 100, now[0] - 80)]
    bridge.run_once()
    make(tmp_path, frigate, clock=lambda: now[0], keep_days=2).run_once()
    assert fetched(frigate, "/exports/") == ["/exports/after.mp4"]
    assert [clip.name.startswith("front_") for clip in clips(tmp_path)] == [True]


def test_search_is_retried_until_it_can_run(tmp_path, frigate):
    frigate.reviews = [review("1.0-abc", NOW - 100, NOW - 80)]
    answers = [False, True]
    bridge = make(tmp_path, frigate, on_index=lambda path: answers.pop(0))
    for _ in range(3):
        bridge.run_once()
    assert answers == []


def test_compression_is_off_unless_switched_on(tmp_path, frigate):
    frigate.reviews = [review("1.0-abc", NOW - 100, NOW - 80)]
    called = []
    make(tmp_path, frigate, on_compress=called.append).run_once()
    assert called == []


def test_compression_waits_for_search_and_runs_once(tmp_path, frigate):
    frigate.reviews = [review("1.0-abc", NOW - 100, NOW - 80)]
    ready, called = [False], []
    bridge = make(tmp_path, frigate, on_index=lambda path: ready[0],
                  on_compress=called.append, compress=True)
    bridge.run_once()
    assert called == []
    ready[0] = True
    bridge.run_once()
    bridge.run_once()
    assert called == clips(tmp_path)


@pytest.mark.parametrize("window, hour, inside", [
    ("", 12, True), ("01:00-06:00", 3, True), ("01:00-06:00", 12, False),
    ("22:00-06:00", 23, True), ("22:00-06:00", 5, True), ("22:00-06:00", 12, False),
    ("nights", 3, False)])
def test_compression_hours(window, hour, inside):
    assert fb.in_hours(window, datetime(2026, 1, 1, hour)) is inside


def test_old_copies_are_deleted_and_records_forgotten(tmp_path, frigate):
    frigate.reviews = [review("1.0-abc", NOW - 100, NOW - 80)]
    now = [NOW]
    bridge = make(tmp_path, frigate, clock=lambda: now[0], keep_days=2)
    bridge.run_once()
    now[0] += 3 * 86400
    frigate.reviews = [review("2.0-def", now[0] - 100, now[0] - 80)]
    bridge.run_once()
    assert len(clips(tmp_path)) == 1 and list(bridge.clips) == ["review-2.0-def"]


def test_the_addon_options_become_settings():
    path = Path(__file__).resolve().parents[2] / "homeassistant" / "svcs" / "run.py"
    spec = importlib.util.spec_from_file_location("svcs_addon_run", path)
    addon = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(addon)
    env = addon.environment({
        "username": "operator", "password": "secret-pass", "allowed_hosts": ["ha.local"],
        "frigate_url": "http://ccab4aaf-frigate:5000", "frigate_verify_tls": True,
        "cameras": [], "labels": ["person", "car"], "compress": False, "keep_days": 0})
    settings = fb.Settings.from_env(env)
    assert (settings.labels, settings.compress, settings.keep_days) == ("person,car", False, 0)
    assert env["SVCS_DASHBOARD_PASSWORD"] == "secret-pass"


@pytest.mark.parametrize("state, searchable", [
    ("done", True), ("failed", True), ("pending", False), ("off", False)])
def test_the_indexer_decides_when_a_clip_is_searchable(monkeypatch, tmp_path, state,
                                                      searchable):
    from surveillance.server.services import auto_index
    monkeypatch.setattr(auto_index, "state", lambda db, path: state)
    clip = tmp_path / "clip.mp4"
    assert fb._searchable(tmp_path / "metadata.db", clip, download_models=False) is searchable


def test_a_clip_still_waiting_does_not_hold_back_the_others(tmp_path, frigate):
    frigate.reviews = [review("1.0-abc", NOW - 100, NOW - 80),
                       review("2.0-def", NOW - 50, NOW - 30)]
    asked = []
    make(tmp_path, frigate, on_index=lambda path: asked.append(path) or False).run_once()
    assert sorted(asked) == clips(tmp_path)


def test_search_follows_the_compressed_copy(monkeypatch, tmp_path):
    from surveillance.server.services import autocompress_runner
    from surveillance.storage.db import deep_objects
    from surveillance.storage.db.schema import initialize_database
    db = tmp_path / "metadata.db"
    initialize_database(db)
    deep_objects.ensure_tables(db)
    original, smaller = tmp_path / "frigate" / "a.mp4", tmp_path / "compressed" / "a.mp4"
    for path in (original, smaller):
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x")
    deep_objects.save(db, str(original), 20.0, "2026-01-01T00:00:00", [])
    monkeypatch.setattr(autocompress_runner, "compress_file",
                        lambda *args: {"output": str(smaller)})
    assert fb._compress_copy(db, tmp_path, original) == smaller
    assert [v["path"] for v in deep_objects.videos(db)] == [str(smaller)]
    assert not original.exists()
