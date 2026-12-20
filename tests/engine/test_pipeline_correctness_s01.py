"""Correctness fixes from the S01 review of the pipeline loop.

S01-001: segment audio starts at the segment's own offset, and modes that drop
         frames (mode1, mode3) do not mux audio at all.
S01-004: enhance_every_n=1 enhances every frame, and values below 1 are a 400.
S01-005: with upscale_output the mode2 background matches the upscaled frames.
S01-002: mode0 keeps the warmup frames it promises; other modes still skip them.
"""

from concurrent.futures import Future
from pathlib import Path

import numpy as np
import pytest

import surveillance.engine.pipeline.pipeline as pp
from surveillance.engine.pipeline.pipeline import run_pipeline


class _Source:
    def __init__(self, frames, fps=10.0):
        self.frames = frames
        self.i = 0
        self.fps = fps
        self.width = frames[0].shape[1]
        self.height = frames[0].shape[0]

    def read(self):
        if self.i < len(self.frames):
            self.i += 1
            return True, self.frames[self.i - 1]
        return False, None

    def release(self):
        pass

    def get_warmup_frames(self, fallback):
        return 0


class _Region:
    def __init__(self):
        self.x, self.y, self.w, self.h = 8, 8, 20, 20

    def to_tuple(self):
        return (self.x, self.y, self.w, self.h)


class _Subtractor:
    def __init__(self, *a, **k):
        pass

    def apply(self, frame):
        return np.zeros(frame.shape[:2], dtype=np.uint8)

    def get_foreground_regions(self, mask):
        return [_Region()]

    def draw_regions(self, frame, regions):
        return frame


class _Encoder:
    def __init__(self, log):
        self.log = log

    def begin_segment(self, **kwargs):
        self.log.setdefault("begin", []).append(kwargs)

    def write_frame(self, frame, background_frame=None, **kwargs):
        self.log.setdefault("frames", []).append(frame.shape)
        if background_frame is not None:
            self.log.setdefault("backgrounds", []).append(background_frame.shape)

    def abort_segment(self):
        pass

    def finish_segment(self, **kwargs):
        return {"file_path": "dummy.mp4", "avg_sharpness": None, "sharpness_label": None}

    def get_storage_report(self):
        return {}


class _Enhancer:
    backend = "bicubic"

    def __init__(self, scale=2, **kwargs):
        self.scale = scale

    def upscale_frame(self, frame):
        return np.repeat(np.repeat(frame, self.scale, axis=0), self.scale, axis=1)


def _patch(monkeypatch, frames, log, fps=10.0):
    monkeypatch.setattr(pp, "FrameSource", lambda *a, **k: _Source(frames, fps))
    monkeypatch.setattr(pp, "BackgroundSubtractor", _Subtractor)
    monkeypatch.setattr(pp, "initialize_database", lambda *a, **k: None)
    monkeypatch.setattr(pp, "ROIEncoder", lambda *a, **k: _Encoder(log))
    monkeypatch.setattr(pp, "Enhancer", _Enhancer)


def _frames(n, side=64):
    return [np.full((side, side, 3), 100, dtype=np.uint8) for _ in range(n)]


class _InlineExecutor:
    """Runs each job at submit time, so shutdown cannot cancel queued ones."""

    def __init__(self, *a, **k):
        pass

    def submit(self, fn, *args):
        fut = Future()
        fut.set_result(fn(*args))
        return fut

    def shutdown(self, *a, **k):
        pass


def _count_enhance_calls(monkeypatch):
    calls = []

    def fake_enhance(frame, eligible, enhancer):
        calls.append(len(eligible))
        return []

    monkeypatch.setattr(pp, "ThreadPoolExecutor", _InlineExecutor)
    monkeypatch.setattr(pp, "_enhance_patches", fake_enhance)
    return calls


# S01-004 -------------------------------------------------------------------

def test_enhance_every_n_one_enhances_every_frame(monkeypatch, tmp_path):
    _patch(monkeypatch, _frames(6), {})
    calls = _count_enhance_calls(monkeypatch)
    run_pipeline(
        input_source="dummy.mp4", camera_id="cam_s01", output_dir=str(tmp_path),
        segment_seconds=60, mode="mode0", warmup_frames=0,
        enhance=True, enhance_every_n=1, enhance_scale=2,
    )
    assert len(calls) == 6


def test_enhance_every_n_three_enhances_frames_one_and_four(monkeypatch, tmp_path):
    _patch(monkeypatch, _frames(6), {})
    calls = _count_enhance_calls(monkeypatch)
    run_pipeline(
        input_source="dummy.mp4", camera_id="cam_s01", output_dir=str(tmp_path),
        segment_seconds=60, mode="mode0", warmup_frames=0,
        enhance=True, enhance_every_n=3, enhance_scale=2,
    )
    assert len(calls) == 2


@pytest.mark.parametrize("bad", [0, -2])
def test_start_config_rejects_enhance_every_n_below_one(bad):
    from surveillance.server.routes import pipeline_bp

    with pytest.raises(ValueError, match="enhance_every_n"):
        pipeline_bp._build_start_config(
            {"enhance_every_n": bad}, "cam", "in.mp4", "out", None)


def test_start_config_keeps_valid_enhance_every_n():
    from surveillance.server.routes import pipeline_bp

    cfg = pipeline_bp._build_start_config(
        {"enhance_every_n": 1}, "cam", "in.mp4", "out", None)
    assert cfg["enhance_every_n"] == 1


# S01-005 -------------------------------------------------------------------

def test_mode2_upscaled_background_matches_upscaled_frames(monkeypatch, tmp_path):
    log = {}
    _patch(monkeypatch, _frames(4), log)
    run_pipeline(
        input_source="dummy.mp4", camera_id="cam_s01", output_dir=str(tmp_path),
        segment_seconds=60, mode="mode2", warmup_frames=0,
        upscale_output=True, enhance_scale=2,
    )
    assert log["frames"], "mode2 should write the detected frames"
    assert set(log["frames"]) == {(128, 128, 3)}
    assert log["backgrounds"]
    assert set(log["backgrounds"]) == {(128, 128, 3)}


# S01-001 -------------------------------------------------------------------

@pytest.mark.parametrize("mode,expected", [
    ("mode0", True), ("mode1", False), ("mode2", True), ("mode3", False),
])
def test_audio_mux_only_for_modes_that_keep_every_frame(monkeypatch, tmp_path, mode, expected):
    log = {}
    _patch(monkeypatch, _frames(3), log)
    run_pipeline(
        input_source="dummy.mp4", camera_id="cam_s01", output_dir=str(tmp_path),
        segment_seconds=60, mode=mode, warmup_frames=0,
    )
    assert log["begin"]
    assert all(b["mux_audio"] is expected for b in log["begin"])
    assert log["begin"][0]["source_path"] == "dummy.mp4"


def test_second_segment_audio_starts_at_its_offset(monkeypatch, tmp_path):
    log = {}
    # 1 second segments at 10 fps: the second segment opens on frame 10.
    _patch(monkeypatch, _frames(25), log, fps=10.0)
    run_pipeline(
        input_source="dummy.mp4", camera_id="cam_s01", output_dir=str(tmp_path),
        segment_seconds=1, mode="mode0", warmup_frames=0,
    )
    starts = [b["audio_start_s"] for b in log["begin"]]
    assert len(starts) >= 2
    assert starts[0] == pytest.approx(0.0)
    assert starts[1] == pytest.approx(1.0)


class _FailedProc:
    returncode = 1


def _mux_args(monkeypatch, tmp_path, **kwargs):
    from surveillance.engine.compression import roi_encoder as re_mod

    enc = re_mod.ROIEncoder.__new__(re_mod.ROIEncoder)
    enc._source_has_audio = True
    seen = {}

    def fake_run(args, **_kw):
        seen["args"] = args
        return _FailedProc()

    monkeypatch.setattr(re_mod.subprocess, "run", fake_run)
    video = Path(tmp_path) / "seg.mp4"
    video.write_bytes(b"x")
    enc._mux_audio_from_source(video, "src.mp4", **kwargs)
    return seen["args"]


def test_mux_seeks_into_source_when_start_is_set(monkeypatch, tmp_path):
    args = _mux_args(monkeypatch, tmp_path, start_s=12.5)
    i_src = args.index("src.mp4")
    from surveillance.media.ffmpeg import LOCAL_INPUT_PROTOCOLS
    n = len(LOCAL_INPUT_PROTOCOLS)
    assert args[i_src - 3 - n:i_src] == ["-ss", "12.500", *LOCAL_INPUT_PROTOCOLS, "-i"]


def test_mux_has_no_seek_for_first_segment(monkeypatch, tmp_path):
    args = _mux_args(monkeypatch, tmp_path)
    assert "-ss" not in args


# S01-002 -------------------------------------------------------------------

class _WarmupSource(_Source):
    def get_warmup_frames(self, fallback):
        return fallback


@pytest.mark.parametrize("mode,expected_frames", [("mode0", 8), ("mode1", 5)])
def test_warmup_frames_are_kept_only_in_mode0(monkeypatch, tmp_path, mode, expected_frames):
    log = {}
    _patch(monkeypatch, _frames(8), log)
    monkeypatch.setattr(pp, "FrameSource", lambda *a, **k: _WarmupSource(_frames(8)))
    run_pipeline(
        input_source="dummy.mp4", camera_id="cam_s01", output_dir=str(tmp_path),
        segment_seconds=60, mode=mode, warmup_frames=3,
    )
    assert len(log["frames"]) == expected_frames
    assert log["begin"][0]["audio_start_s"] == pytest.approx(
        0.0 if mode == "mode0" else 0.3)


# Review follow-up for PR 99 -------------------------------------------------

@pytest.mark.parametrize("url", ["rtsp://cam.local/stream", "http://192.168.1.5/live", "rtmp://h/app/key"])
def test_live_sources_are_not_remuxed_for_audio(monkeypatch, tmp_path, url):
    from surveillance.engine.compression import roi_encoder as re_mod

    enc = re_mod.ROIEncoder.__new__(re_mod.ROIEncoder)
    enc._source_has_audio = True
    ran = []
    monkeypatch.setattr(re_mod.subprocess, "run", lambda *a, **k: ran.append(a))
    video = Path(tmp_path) / "seg.mp4"
    video.write_bytes(b"x")
    enc._mux_audio_from_source(video, url, start_s=30.0)
    assert ran == []
    assert video.read_bytes() == b"x"


class _NeverDoneExecutor:
    """Accepts jobs but never finishes them, like an enhancer that is far slower than the frames."""

    submitted = 0

    def __init__(self, *a, **k):
        pass

    def submit(self, fn, *args):
        type(self).submitted += 1
        return Future()  # stays pending

    def shutdown(self, *a, **k):
        pass


def test_a_slow_enhancer_never_has_more_than_one_job_queued(monkeypatch, tmp_path):
    _patch(monkeypatch, _frames(12), {})
    _NeverDoneExecutor.submitted = 0
    monkeypatch.setattr(pp, "ThreadPoolExecutor", _NeverDoneExecutor)
    run_pipeline(
        input_source="dummy.mp4", camera_id="cam_s01", output_dir=str(tmp_path),
        segment_seconds=60, mode="mode0", warmup_frames=0,
        enhance=True, enhance_every_n=1, enhance_scale=2,
    )
    assert _NeverDoneExecutor.submitted == 1


def test_enhancement_runs_on_frames_one_and_four_not_two_and_five(monkeypatch, tmp_path):
    frames = [np.full((64, 64, 3), 10 * (i + 1), dtype=np.uint8) for i in range(6)]
    _patch(monkeypatch, frames, {})
    seen = []

    def fake_enhance(frame, eligible, enhancer):
        seen.append(int(frame[0, 0, 0]))
        return []

    monkeypatch.setattr(pp, "ThreadPoolExecutor", _InlineExecutor)
    monkeypatch.setattr(pp, "_enhance_patches", fake_enhance)
    run_pipeline(
        input_source="dummy.mp4", camera_id="cam_s01", output_dir=str(tmp_path),
        segment_seconds=60, mode="mode0", warmup_frames=0,
        enhance=True, enhance_every_n=3, enhance_scale=2,
    )
    assert seen == [10, 40]
