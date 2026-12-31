"""Numbers shown on the Metrics tab while a video compresses."""

import numpy as np
import pytest

from surveillance.server.services import live_metrics
from surveillance.server.state import _state_lock, _status


class _Encoder:
    def __init__(self, path):
        self._stream_path = path
        self._stream_process = object()
        self._stream_roi_count = 0
        self._stream_frame_count = 0


@pytest.fixture()
def status():
    with _state_lock:
        saved = dict(_status)
        _status.update(running=True, frame_count=0, total_frames=100,
                       segment_count=0, segment_files=[])
    yield _status
    with _state_lock:
        _status.clear()
        _status.update(saved)


def _run(tmp_path, source_bytes=1_000_000):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"s" * source_bytes)
    out = tmp_path / "out.mp4"
    encoder = _Encoder(out)
    run = live_metrics.LiveRun(str(source), lambda: encoder)
    run.source_fps = 10.0
    return run, encoder, out


def test_counts_the_segment_that_is_still_open(tmp_path, status):
    run, encoder, out = _run(tmp_path)
    out.write_bytes(b"x" * 100_000)
    encoder._stream_frame_count, encoder._stream_roi_count = 50, 100
    status["frame_count"] = 50
    now = run.sample(run.started + 5)
    assert now["output_bytes"] == 100_000
    assert now["fps"] == 10.0 and now["realtime"] == 1.0
    assert now["eta_s"] == 5
    assert now["motion"] == 2.0
    assert now["kbps"] == 160
    assert now["smaller_by"] == 5.0


def test_encrypted_and_discarded_segments(tmp_path, status):
    run, encoder, out = _run(tmp_path)
    out.write_bytes(b"x" * 80_000)
    run.sample()
    out.rename(tmp_path / "out.mp4.enc")
    encoder._stream_process = None
    assert run.sample()["output_bytes"] == 80_000
    (tmp_path / "out.mp4.enc").unlink()
    assert run.sample()["output_bytes"] == 0


def test_picture_numbers_come_from_two_neighbouring_frames(tmp_path, status):
    run, _, _ = _run(tmp_path)
    flat = np.full((32, 32, 3), 128, np.uint8)
    half = flat.copy()
    half[:, :16] = 0
    run.saw_frame(flat)
    run.saw_frame(half)
    now = run.sample()
    assert now["ti"] == 64.0 and now["si"] > 0


def test_a_long_run_keeps_its_whole_history(tmp_path, status):
    run, _, _ = _run(tmp_path)
    for i in range(5000):
        run.sample(run.started + i + 1)
    times = run.snapshot()["history"]["t"]
    assert len(times) < 900
    assert times[0] < 10 and times[-1] > 4900
