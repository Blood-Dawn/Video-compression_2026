"""Segment CRF choice and opening-frame stats (audit A01-001, A01-013)."""

import numpy as np

import surveillance.engine.pipeline.pipeline as pp
from surveillance.engine.pipeline.pipeline import run_pipeline
from tests.engine.test_pipeline_correctness_s01 import (
    _Region, _Subtractor, _frames, _patch,
)


class _QuietThenBusy(_Subtractor):
    """No regions for the first frames, then one."""

    def __init__(self, *a, **k):
        self.n = 0

    def get_foreground_regions(self, mask):
        self.n += 1
        return [] if self.n <= 3 else [_Region()]


def _run(monkeypatch, tmp_path, mode):
    log = {}
    _patch(monkeypatch, _frames(8), log)
    monkeypatch.setattr(pp, "BackgroundSubtractor", _QuietThenBusy)
    run_pipeline(input_source="dummy.mp4", camera_id="cam_open", output_dir=str(tmp_path),
                 segment_seconds=60, mode=mode, warmup_frames=0)
    return log


def test_mode2_segment_opened_on_an_empty_frame_still_uses_the_target_crf(monkeypatch, tmp_path):
    log = _run(monkeypatch, tmp_path, "mode2")
    assert log["begin"][0]["has_targets"] is True


def test_mode1_segment_still_opens_on_a_detection(monkeypatch, tmp_path):
    log = _run(monkeypatch, tmp_path, "mode1")
    assert log["begin"][0]["has_targets"] is True


def test_opening_frame_counts_toward_the_segment_stats(monkeypatch, tmp_path):
    seen = []
    orig = pp._SegmentStats.observe_frame

    def spy(self, frame, regions):
        seen.append(len(regions))
        return orig(self, frame, regions)

    monkeypatch.setattr(pp._SegmentStats, "observe_frame", spy)
    _run(monkeypatch, tmp_path, "mode1")
    assert len(seen) == 5  # frames 4 to 8: the opening frame plus four more
