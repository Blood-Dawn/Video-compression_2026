"""
Output names carry the mode, and the Library counts one original however many
times it was compressed.

Author: Bloodawn (KheivenD), 2026-12-27.
"""

import sqlite3

from surveillance.engine.compression.roi_encoder import _unique_segment_path
from surveillance.server.routes import library_bp as lb
from surveillance.server.services import library_labels as ll
from surveillance.storage import compressed_index as cidx


def _file(path, size=10):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def test_name_carries_the_mode(tmp_path):
    first = _unique_segment_path(tmp_path, "gate", "20261227T140009Z", "mode2")
    assert first.name == "gate_mode2_20261227T140009Z.mp4"
    _file(first)
    again = _unique_segment_path(tmp_path, "gate", "20261227T140009Z", "mode2")
    assert again.name == "gate_mode2_20261227T140009Z_1.mp4"
    assert _unique_segment_path(tmp_path, "gate", "20261227T140009Z").name == \
        "gate_20261227T140009Z.mp4"


def test_mode_read_from_the_encoder_suffix_not_the_source_name():
    assert ll.mode_of("out/clip_mode1_mode3_20261227T140009Z.mp4") == "mode3"
    assert ll.mode_of("out/clip_mode2_20261227T140009Z_1.mp4.enc") == "mode2"
    assert ll.mode_of("out/clip_20261227T140009Z.mp4") is None


def test_every_output_of_one_source_stays_compressed(tmp_path):
    index = tmp_path / "index.json"
    src = _file(tmp_path / "in" / "gate.mp4", 100)
    outs = [_file(tmp_path / "out" / f"gate_mode{m}_2026122{m}T000000Z.mp4") for m in (1, 2, 3)]
    for out in outs:
        cidx.record(src, out, index_path=index)
    assert [cidx.classify(o, index_path=index) for o in outs] == ["compressed"] * 3

    outs[2].unlink()                     # the newest goes, the others remain
    cidx.prune_missing(index_path=index)
    entry = cidx.lookup(src, index_path=index)
    assert entry["output"] == str(outs[1].resolve())
    assert cidx.classify(outs[0], index_path=index) == "compressed"


def test_library_counts_clips_the_index_forgot(tmp_path, monkeypatch):
    """Files made before 4.2: only metadata.db remembers the older ones."""
    monkeypatch.setattr(cidx, "_load", lambda *a, **k: {"entries": {}})
    src = _file(tmp_path / "uploads" / "gate.mp4")
    old = [_file(tmp_path / f"gate_20261227T13{m}000Z.mp4") for m in (1, 2, 3)]
    lookalike = _file(tmp_path / "uploads" / "cam_20261227T120000Z.mp4")
    with sqlite3.connect(tmp_path / "metadata.db") as conn:
        conn.execute("CREATE TABLE segments (file_path TEXT, object_classes TEXT)")
        conn.executemany("INSERT INTO segments (file_path) VALUES (?)",
                         [(str(o),) for o in old])
    items = [{"path": str(p), "_resolved": str(p.resolve())} for p in [src, *old, lookalike]]
    lb._classify_items(items)
    assert [i["kind"] for i in items] == \
        ["original", "compressed", "compressed", "compressed", "original"]
