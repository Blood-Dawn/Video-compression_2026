"""
tests/server/test_upload_sources.py - a phone upload is labeled with the phone's name.

A paired phone finishes a chunked upload; the server records which device sent
it, and the Library attaches "from_device" to that file and to any compressed
copy whose recorded source is that file.

Author: Bloodawn (KheivenD), 2026-12-09.
"""

import hashlib
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.server.app import app as flask_app  # noqa: E402
from surveillance.server.routes import ingest_bp as ing  # noqa: E402
from surveillance.server.services import upload_sources as us  # noqa: E402


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(us, "_store_path", lambda: tmp_path / "upload_sources.json")
    return tmp_path


def test_record_and_attach(store, tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    us.record(str(clip), "Pixel 8")
    items = [{"path": str(clip)},
             {"path": str(tmp_path / "out.mp4"), "source": str(clip)},
             {"path": str(tmp_path / "other.mp4")}]
    us.attach(items)
    assert items[0]["from_device"] == "Pixel 8"
    assert items[1]["from_device"] == "Pixel 8"
    assert "from_device" not in items[2]


def test_broken_store_means_no_labels(store):
    (store / "upload_sources.json").write_text("{not json", encoding="utf-8")
    items = [{"path": "a.mp4"}]
    assert us.attach(items) == [{"path": "a.mp4"}]
    assert us.device_for("a.mp4") is None


def test_record_ignores_blank_device(store, tmp_path):
    us.record(str(tmp_path / "a.mp4"), "   ")
    assert not (store / "upload_sources.json").exists()


PAYLOAD = b"fake-video-bytes-" * 50


@pytest.fixture()
def client(tmp_path, monkeypatch, store):
    (tmp_path / "tmp").mkdir(exist_ok=True)
    (tmp_path / "uploads").mkdir(exist_ok=True)
    monkeypatch.setattr(ing, "_tmp_dir", lambda: tmp_path / "tmp")
    monkeypatch.setattr(ing, "_upload_dir", lambda: tmp_path / "uploads")
    monkeypatch.setattr(ing, "_verify_video", lambda p: True)
    flask_app.config["TESTING"] = True
    with flask_app.test_client() as c:
        yield c


def _upload(c):
    uid = c.post("/api/upload/begin",
                 json={"name": "phone.mp4", "size": len(PAYLOAD)}).get_json()["upload_id"]
    c.post(f"/api/upload/chunk?upload_id={uid}&offset=0", data=PAYLOAD)
    return c.post("/api/upload/finish", json={
        "upload_id": uid, "sha256": hashlib.sha256(PAYLOAD).hexdigest()}).get_json()


def test_finish_from_a_phone_records_its_name(client, monkeypatch):
    class Rec:
        id = "dev1"
        label = "Kheiven's Pixel"
        device_name = "Pixel 8"
        custom_label = True

    monkeypatch.setattr(ing, "current_device_id", lambda: "dev1")
    monkeypatch.setattr(ing._device_tokens, "list_tokens", lambda: [Rec()])
    body = _upload(client)
    assert body["ok"] is True
    assert body["from_device"] == "Kheiven's Pixel"
    assert us.device_for(body["path"]) == "Kheiven's Pixel"


def test_finish_from_the_dashboard_records_nothing(client, monkeypatch):
    monkeypatch.setattr(ing, "current_device_id", lambda: None)
    body = _upload(client)
    assert body["ok"] is True
    assert body["from_device"] is None
    assert us.device_for(body["path"]) is None


def test_finish_with_auth_off_still_reads_the_phone_token(client, monkeypatch):
    class Rec:
        id = "dev2"
        label = ""
        device_name = "Galaxy S24"

    monkeypatch.setattr(ing, "current_device_id", lambda: None)
    monkeypatch.setattr(ing._device_tokens, "verify_token",
                        lambda tok, **kw: Rec() if tok == "svcs_good" else None)
    monkeypatch.setattr(ing._device_tokens, "list_tokens", lambda: [Rec()])
    uid = client.post("/api/upload/begin",
                      json={"name": "phone.mp4", "size": len(PAYLOAD)}).get_json()["upload_id"]
    client.post(f"/api/upload/chunk?upload_id={uid}&offset=0", data=PAYLOAD)
    body = client.post("/api/upload/finish",
                       headers={"Authorization": "Bearer svcs_good"},
                       json={"upload_id": uid,
                             "sha256": hashlib.sha256(PAYLOAD).hexdigest()}).get_json()
    assert body["from_device"] == "Galaxy S24"


def test_placeholder_label_falls_back_to_the_phone_name(client, monkeypatch):
    class Rec:
        id = "dev3"
        label = "New device (waiting for the phone)"
        device_name = None
        custom_label = False

    monkeypatch.setattr(ing, "current_device_id", lambda: "dev3")
    monkeypatch.setattr(ing._device_tokens, "list_tokens", lambda: [Rec()])
    uid = client.post("/api/upload/begin",
                      json={"name": "phone.mp4", "size": len(PAYLOAD)}).get_json()["upload_id"]
    client.post(f"/api/upload/chunk?upload_id={uid}&offset=0", data=PAYLOAD)
    body = client.post("/api/upload/finish",
                       headers={"X-SVCS-Device-Name": "Pixel 9 Pro"},
                       json={"upload_id": uid,
                             "sha256": hashlib.sha256(PAYLOAD).hexdigest()}).get_json()
    assert body["from_device"] == "Pixel 9 Pro"


def test_phone_upload_shows_up_in_arrivals(client, monkeypatch):
    class Rec:
        id = "dev4"
        label = "Pixel 8"
        device_name = "Pixel 8"
        custom_label = False

    start = client.get("/api/upload/arrivals").get_json()
    assert start["items"] == []          # since<0: position only, no replay
    monkeypatch.setattr(ing, "current_device_id", lambda: "dev4")
    monkeypatch.setattr(ing._device_tokens, "list_tokens", lambda: [Rec()])
    body = _upload(client)
    got = client.get(f"/api/upload/arrivals?since={start['latest']}").get_json()
    assert [a["name"] for a in got["items"]] == [Path(body["path"]).name]
    assert got["items"][0]["device"] == "Pixel 8"
    assert got["latest"] == start["latest"] + 1


def test_dashboard_upload_is_not_an_arrival(client, monkeypatch):
    start = client.get("/api/upload/arrivals").get_json()["latest"]
    monkeypatch.setattr(ing, "current_device_id", lambda: None)
    _upload(client)
    assert client.get(f"/api/upload/arrivals?since={start}").get_json()["items"] == []


def test_upload_folder_route(client, tmp_path):
    assert client.get("/api/upload/folder").get_json()["folder"] == str(tmp_path / "uploads")
