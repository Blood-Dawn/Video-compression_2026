"""Tests for the Frigate archive app (homeassistant/svcs_compressor)."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

_SOURCE = Path(__file__).resolve().parents[2] / "homeassistant" / "svcs_compressor" / "frigate_archive.py"
_spec = importlib.util.spec_from_file_location("frigate_archive", _SOURCE)
fa = importlib.util.module_from_spec(_spec)
sys.modules["frigate_archive"] = fa
_spec.loader.exec_module(fa)

NOW = datetime(2026, 12, 26, 15, 30, tzinfo=timezone.utc)
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


@pytest.fixture
def settings(tmp_path):
    return fa.Settings(recordings=tmp_path / "recordings", exports=tmp_path / "exports",
                       output=tmp_path / "archive", min_free_gb=0,
                       archive_recordings=True, archive_exports=True)


def _segment(settings, hour, camera, name, data=b"x" * 100):
    path = settings.recordings / "2026-12-26" / hour / camera / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _export(settings, name, data=b"x" * 100, age=3600):
    path = settings.exports / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (NOW.timestamp() - age,) * 2)
    return path


def test_options_file_wins_over_environment(tmp_path):
    options = tmp_path / "options.json"
    options.write_text(json.dumps({"preset": "motion_event", "cameras": ["door"]}))
    got = fa.load_settings(options, env={"SVCS_PRESET": "continuous_cctv",
                                         "SVCS_DELAY_MINUTES": "30",
                                         "SVCS_ARCHIVE_EXPORTS": "false"})
    assert (got.preset, got.cameras, got.delay_minutes, got.archive_exports) == (
        "motion_event", ("door",), 30, False)


def test_only_finished_hours_are_taken(settings):
    _segment(settings, "13", "door", "00.00.mp4")
    _segment(settings, "13", "door", "00.10.mp4")
    _segment(settings, "15", "door", "00.00.mp4")   # still being recorded
    jobs = fa.hour_jobs(settings, NOW)
    assert [j.dest.name for j in jobs] == ["door_2026-12-26_13.mp4"]
    assert [s.name for s in jobs[0].sources] == ["00.00.mp4", "00.10.mp4"]


def test_delay_holds_back_an_hour_that_just_ended(settings):
    _segment(settings, "14", "door", "59.50.mp4")
    just_after = datetime(2026, 12, 26, 15, 5, tzinfo=timezone.utc)
    assert fa.hour_jobs(settings, just_after) == []
    assert len(fa.hour_jobs(settings, NOW)) == 1


def test_camera_filter_and_already_archived(settings):
    _segment(settings, "13", "door", "00.00.mp4")
    _segment(settings, "13", "yard", "00.00.mp4")
    settings.cameras = ("yard",)
    job, = fa.hour_jobs(settings, NOW)
    assert job.dest.parts[-3] == "yard"
    job.dest.parent.mkdir(parents=True)
    job.dest.write_bytes(b"done")
    assert fa.hour_jobs(settings, NOW) == []


def test_both_switches_are_off_by_default(tmp_path):
    got = fa.load_settings(tmp_path / "none.json", env={})
    assert (got.archive_recordings, got.archive_exports) == (False, False)
    got.recordings, got.exports = tmp_path / "recordings", tmp_path / "exports"
    got.output, got.min_free_gb = tmp_path / "archive", 0
    _segment(got, "13", "door", "00.00.mp4")
    _export(got, "clip.mp4")
    assert fa.scan_once(got, {}, NOW) == 0


def test_app_options_match_the_code():
    yaml = pytest.importorskip("yaml")
    config = yaml.safe_load((_SOURCE.parent / "config.yaml").read_text(encoding="utf-8"))
    defaults = fa.Settings()
    for name, value in config["options"].items():
        expected = getattr(defaults, name)
        assert value == (list(expected) if name == "cameras" else expected), name


def test_sub_stream_folders_are_skipped(settings):
    _segment(settings, "13", "door", "00.00.mp4")
    _segment(settings, "13", "door@sub", "00.00.mp4")
    assert [j.dest.parts[-3] for j in fa.hour_jobs(settings, NOW)] == ["door"]


def test_work_folders_from_a_stopped_run_are_removed(settings):
    (settings.output / ".work-abc").mkdir(parents=True)
    (settings.output / "door").mkdir()
    fa.clear_leftovers(settings)
    assert [p.name for p in settings.output.iterdir()] == ["door"]


def test_export_still_being_written_waits(settings):
    _export(settings, "new.mp4", age=5)
    _export(settings, "old.mp4")
    assert [j.dest.name for j in fa.export_jobs(settings, NOW)] == ["old.mp4"]


def _fake_compress(size):
    def compress(source, camera_id, work, preset):
        out = work / "made.mp4"
        out.write_bytes(b"y" * size)
        return out
    return compress


@pytest.fixture
def no_lead_in(monkeypatch):
    """The fake exports below are not real videos."""
    monkeypatch.setattr(fa, "add_lead_in", lambda original, work: original)


@pytest.mark.usefixtures("no_lead_in")
def test_smaller_result_is_kept_and_source_untouched(settings, monkeypatch):
    source = _export(settings, "clip.mp4")
    monkeypatch.setattr(fa, "compress", _fake_compress(10))
    assert fa.scan_once(settings, {}, NOW) == 1
    assert (settings.output / "exports" / "clip.mp4").read_bytes() == b"y" * 10
    assert source.read_bytes() == b"x" * 100
    assert [p.name for p in settings.output.iterdir()] == ["exports"]   # work folder removed


@pytest.mark.usefixtures("no_lead_in")
def test_bigger_result_is_replaced_by_the_original(settings, monkeypatch):
    _export(settings, "clip.mp4")
    monkeypatch.setattr(fa, "compress", _fake_compress(500))
    fa.scan_once(settings, {}, NOW)
    assert (settings.output / "exports" / "clip.mp4").read_bytes() == b"x" * 100


@pytest.mark.usefixtures("no_lead_in")
def test_a_bad_file_is_dropped_after_three_tries(settings, monkeypatch):
    _export(settings, "bad.mp4")
    calls = []

    def boom(*args):
        calls.append(1)
        raise RuntimeError("corrupt")

    monkeypatch.setattr(fa, "compress", boom)
    failures = {}
    for _ in range(5):
        assert fa.scan_once(settings, failures, NOW) == 0
    assert len(calls) == fa.MAX_ATTEMPTS
    assert not (settings.output / "exports").exists()


@pytest.mark.usefixtures("no_lead_in")
def test_low_disk_space_stops_the_pass(settings, monkeypatch):
    _export(settings, "clip.mp4")
    settings.min_free_gb = 10 ** 9
    monkeypatch.setattr(fa, "compress", _fake_compress(10))
    assert fa.scan_once(settings, {}, NOW) == 0


@pytest.mark.parametrize("frames", [1, 60, 150, 300, 1079, 1080, 108000])
def test_warmup_length_matches_the_pipeline(frames):
    """Same rule as pipeline.py, applied to the footage plus its lead-in."""
    lead = fa.warmup_length(frames)
    assert lead >= min(120, max(15, (frames + lead) // 10))


@needs_ffmpeg
@pytest.mark.parametrize("preset,seconds", [("continuous_cctv", 10), ("continuous_cctv", 45)])
def test_real_segments_are_joined_without_losing_footage(settings, preset, seconds):
    pytest.importorskip("cv2")
    settings.preset = preset
    for name in ("00.00.mp4", "00.10.mp4"):
        path = _segment(settings, "13", "front door", name)
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error",
             "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=15:duration={seconds}",
             "-f", "lavfi", "-i", f"sine=duration={seconds}",
             "-c:v", "libx264", "-b:v", "3M", "-pix_fmt", "yuv420p", "-c:a", "aac",
             "-shortest", str(path)],
            check=True)
    sources = sorted(settings.recordings.rglob("*.mp4"))
    before = sum(p.stat().st_size for p in sources)
    frames = sum(fa.probe_frames(p)[0] for p in sources)

    assert fa.scan_once(settings, {}, NOW) == 1

    made = settings.output / "front door" / "2026-12-26" / "front door_2026-12-26_13.mp4"
    # Nothing lost; at most a few repeated frames at the very start.
    assert frames <= fa.probe_frames(made)[0] <= frames + 6
    assert made.stat().st_size < before
