"""One definition of live vs file sources in the pipeline (audit A01-006)."""

import os
from pathlib import Path

from surveillance.engine.pipeline import pipeline as pl


def test_denoise_auto_never_opens_a_network_url(monkeypatch):
    opened = []
    monkeypatch.setattr(pl.cv2, "VideoCapture", lambda *a: opened.append(a))
    assert pl._resolve_denoise("auto", "mode1", "rtsp://user:secret@10.0.0.5/stream") == ""
    assert opened == []


def test_vmaf_target_skips_network_urls():
    assert pl._apply_vmaf_target("rtsp://h/x", "libx264", 21, 93.0, "veryfast") == 21


def test_a_pathlike_file_is_not_a_live_source(tmp_path):
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    assert isinstance(Path(clip), os.PathLike)
    run = pl._PipelineRun.__new__(pl._PipelineRun)
    run.input_source = Path(clip)
    run.o = type("O", (), {"overlays": False})()
    run.mode = "mode1"
    run.fps = 10.0
    run.mode2_clean_frames = run.mode2_background_lag_frames = run.mode2_post_warmup_guard_frames = 1
    run._init_state()
    assert run._is_live_source is False
