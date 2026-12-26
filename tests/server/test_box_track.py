"""Boxes kept beside a clean clip, and drawn by the player on request."""
import gzip
import json
import threading

import numpy as np
import pytest

from surveillance.engine.compression.roi_encoder import ROIEncoder
from surveillance.server.routes import library_bp as lib
from surveillance.storage import box_track

BOXES = [(8, 8, 24, 24)]


def _record(tmp_path, burn, encrypt=False, boxes=BOXES):
    enc = ROIEncoder(output_dir=str(tmp_path), db_path=str(tmp_path / "m.db"),
                     codec="libx264", draw_roi_boxes=burn)
    frame = np.zeros((64, 64, 3), np.uint8)
    enc.begin_segment(frame.shape, 10.0, encrypt=encrypt,
                      encrypt_password="correct horse battery" if encrypt else None)
    for i in range(6):
        enc.write_frame(frame, boxes=boxes if i >= 2 else [], labels=["car"] if i >= 2 else [])
    return enc.finish_segment()["file_path"]


def _lines(clip):
    with gzip.open(box_track.sidecar_path(clip), "rt", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


def test_clean_clip_keeps_boxes_beside_it(tmp_path):
    head, *changes = _lines(_record(tmp_path, burn=False))
    assert (head["width"], head["height"], head["fps"]) == (64, 64, 10.0)
    assert changes == [[2, [[8, 8, 24, 24, "car"]]]]


@pytest.mark.parametrize("kwargs", [{"burn": True}, {"burn": False, "encrypt": True},
                                    {"burn": False, "boxes": []}])
def test_no_sidecar_when_burned_locked_or_empty(tmp_path, kwargs):
    _record(tmp_path, **kwargs)
    assert not list(tmp_path.rglob("*" + box_track.SUFFIX))


def test_aborted_segment_leaves_nothing(tmp_path):
    enc = ROIEncoder(output_dir=str(tmp_path), db_path=str(tmp_path / "m.db"), codec="libx264")
    frame = np.zeros((64, 64, 3), np.uint8)
    enc.begin_segment(frame.shape, 10.0)
    enc.write_frame(frame, boxes=BOXES)
    enc.abort_segment()
    assert not list(tmp_path.rglob("*" + box_track.SUFFIX))


def test_route_serves_boxes_and_purge_removes_them(tmp_path, monkeypatch):
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(lib.library_bp)
    monkeypatch.setattr(lib._ps, "allowed_media_roots", lambda: [tmp_path])
    monkeypatch.setattr(lib._cidx, "prune_missing", lambda *a, **k: 0)
    lib._reset_library_cache()
    client = app.test_client()
    clip = _record(tmp_path, burn=False)

    r = client.get("/api/library/boxes", query_string={"path": clip})
    assert r.status_code == 200 and r.headers["Content-Encoding"] == "gzip"
    assert b'"car"' in gzip.decompress(r.data)
    r.close()

    quiet = tmp_path / "quiet.mp4"
    quiet.write_bytes(b"x")
    assert client.get("/api/library/boxes", query_string={"path": str(quiet)}).status_code == 204
    assert client.get("/api/library/boxes", query_string={"path": "/etc/hosts"}).status_code == 400

    body = {"paths": [clip], "folder": str(tmp_path)}
    assert client.post("/api/library/delete", json=body).status_code == 200
    assert box_track.sidecar_path(clip).exists()  # kept so a restore still has them
    listing = client.get("/api/library/trash", query_string={"folder": str(tmp_path)}).get_json()
    r = client.post("/api/library/trash/purge",
                    json={"paths": [i["path"] for i in listing["items"]],
                          "folder": str(tmp_path), "confirm": True})
    assert r.status_code == 200
    assert not box_track.sidecar_path(clip).exists()


def test_stop_during_a_write_leaves_no_sidecar(tmp_path, monkeypatch):
    """The stop button discards from another thread while a frame is being added."""
    writer = box_track.BoxTrackWriter(tmp_path / "clip.mp4", 64, 64, 10.0)
    real_open = gzip.open
    stopper = threading.Thread(target=writer.discard)

    def open_while_stopping(*args, **kwargs):
        stopper.start()
        stopper.join(0.2)  # without a lock the discard finishes right here
        return real_open(*args, **kwargs)

    monkeypatch.setattr(box_track.gzip, "open", open_while_stopping)
    writer.add(0, BOXES)
    stopper.join()
    writer.add(1, [])
    assert not writer.path.exists()
