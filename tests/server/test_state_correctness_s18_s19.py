"""Regression tests for the S18 and S19 correctness findings.

S18-038: factory reset removes every secret and the TLS key.
S19-019: a tripwire fires only when its drawn segment is crossed.
S19-034: a read-only watch folder neither stops the scan nor loops.
S19-047: a corrupt zones config is kept aside, not wiped by the next save.

Author: Bloodawn (KheivenD)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.storage import paths as paths_mod  # noqa: E402
from surveillance.media import watchfolder as wf  # noqa: E402
from surveillance.events import zones_config  # noqa: E402
from surveillance.events.track_events import EventEngine  # noqa: E402


# S18-038 -------------------------------------------------------------------

def test_reset_removes_alert_secrets_and_tls_key(tmp_path, monkeypatch):
    monkeypatch.setattr(paths_mod, "data_dir", lambda: tmp_path)
    for name in ("push_config.json", "webhook_config.json", "security_cam.json",
                 "zones_config.json", "upload_sources.json"):
        (tmp_path / name).write_text("{}")
    (tmp_path / "tls").mkdir()
    (tmp_path / "tls" / "key.pem").write_text("private")
    (tmp_path / "upload_tmp").mkdir()
    (tmp_path / "upload_tmp" / "part").write_bytes(b"x")
    (tmp_path / "compressed_index.json").write_text("{}")
    (tmp_path / "tools").mkdir()

    removed = paths_mod.reset_state()

    assert {"push_config.json", "webhook_config.json", "tls", "upload_tmp"} <= set(removed)
    assert not (tmp_path / "tls").exists()
    assert not (tmp_path / "push_config.json").exists()
    # Kept on purpose: the index of already compressed sources and the tools.
    assert (tmp_path / "compressed_index.json").exists()
    assert (tmp_path / "tools").is_dir()


# S19-019 -------------------------------------------------------------------

def _box_at(cx, cy, w=0.06, h=0.10):
    return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


DOORWAY = {"id": "door", "line": (0.5, 0.4, 0.5, 0.6)}


def _walk(eng, y):
    events = []
    for i, x in enumerate([0.30, 0.40, 0.48, 0.52, 0.60, 0.70]):
        events.extend(eng.step([_box_at(x, y)], t=i * 0.5))
    return [e for e in events if e["kind"] == "line_crossing"]


def test_crossing_the_line_extension_is_not_an_event():
    assert _walk(EventEngine(lines=[DOORWAY]), y=0.15) == []


def test_crossing_the_drawn_segment_is_an_event():
    assert len(_walk(EventEngine(lines=[DOORWAY]), y=0.5)) == 1


# S19-034 -------------------------------------------------------------------

def _read_only_sentinels(monkeypatch):
    real_touch = Path.touch

    def touch(self, *a, **k):
        if self.name.endswith((wf.INGESTED_SUFFIX, wf.PROCESSING_SUFFIX)):
            raise PermissionError(13, "Read-only file system", str(self))
        return real_touch(self, *a, **k)

    monkeypatch.setattr(Path, "touch", touch)


def test_dry_run_on_a_read_only_watch_folder_records_nothing(tmp_path, monkeypatch):
    watch, out = tmp_path / "sdcard", tmp_path / "out"
    watch.mkdir()
    (watch / "clip.mp4").write_bytes(b"\0" * 2048)
    _read_only_sentinels(monkeypatch)

    first = wf.scan_and_ingest(watch, str(out), dry_run=True, settle_seconds=0, stable_checks=1)
    second = wf.scan_and_ingest(watch, str(out), dry_run=True, settle_seconds=0, stable_checks=1)

    assert (first, second) == (1, 0)
    assert not (out / wf.DONE_LIST_NAME).exists()


def test_read_only_folder_does_not_stop_a_real_encode(tmp_path, monkeypatch):
    watch, out = tmp_path / "nas", tmp_path / "out"
    watch.mkdir()
    (watch / "clip.mp4").write_bytes(b"\0" * 2048)
    _read_only_sentinels(monkeypatch)
    calls = []
    import surveillance.engine.pipeline.pipeline as pp
    monkeypatch.setattr(pp, "run_pipeline", lambda **k: calls.append(k["input_source"]))

    assert wf.scan_and_ingest(watch, str(out), settle_seconds=0, stable_checks=1) == 1
    assert wf.scan_and_ingest(watch, str(out), settle_seconds=0, stable_checks=1) == 0
    assert len(calls) == 1


# S19-047 -------------------------------------------------------------------

def test_corrupt_zones_file_is_kept_aside(tmp_path):
    cfg = tmp_path / "zones_config.json"
    cfg.write_text('{"cam_a": {"exclude": [[0, 0, 0.5, 0.5]]}, "cam_b": {"lin', encoding="utf-8")

    zones_config.save_camera_config("cam_c", {"exclude": []}, path_override=cfg)

    bad = tmp_path / "zones_config.json.bad"
    assert bad.exists() and "cam_a" in bad.read_text(encoding="utf-8")
    assert list(json.loads(cfg.read_text(encoding="utf-8"))) == ["cam_c"]


def test_zones_save_leaves_no_temp_files(tmp_path):
    cfg = tmp_path / "zones_config.json"
    zones_config.save_camera_config("cam_a", {"exclude": []}, path_override=cfg)
    zones_config.save_camera_config("cam_b", {"exclude": []}, path_override=cfg)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["zones_config.json"]
    assert set(json.loads(cfg.read_text(encoding="utf-8"))) == {"cam_a", "cam_b"}
