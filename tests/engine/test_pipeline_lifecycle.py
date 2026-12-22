"""Setup failure, interrupt and teardown behaviour of the pipeline (audit A01-003/004/005/015)."""

import pytest

import surveillance.engine.pipeline.pipeline as pp
from surveillance.engine.pipeline.pipeline import run_pipeline
from tests.engine.test_pipeline_correctness_s01 import _Encoder, _Source, _frames, _patch


class _TrackedSource(_Source):
    released = 0

    def release(self):
        type(self).released += 1


def _tracked(monkeypatch, frames=None):
    _TrackedSource.released = 0
    monkeypatch.setattr(pp, "FrameSource", lambda *a, **k: _TrackedSource(frames or _frames(4)))


def test_setup_failure_releases_the_source(monkeypatch, tmp_path):
    _patch(monkeypatch, _frames(3), {})
    _tracked(monkeypatch)

    def boom(*a, **k):
        raise RuntimeError("ffmpeg missing")

    monkeypatch.setattr(pp, "ROIEncoder", boom)
    with pytest.raises(RuntimeError, match="ffmpeg missing"):
        run_pipeline(input_source="dummy.mp4", camera_id="c", output_dir=str(tmp_path), mode="mode0")
    assert _TrackedSource.released == 1


def test_keyboard_interrupt_propagates_after_teardown(monkeypatch, tmp_path):
    _patch(monkeypatch, _frames(3), {})
    _tracked(monkeypatch)

    def read(self):
        raise KeyboardInterrupt

    monkeypatch.setattr(_TrackedSource, "read", read)
    with pytest.raises(KeyboardInterrupt):
        run_pipeline(input_source="dummy.mp4", camera_id="c", output_dir=str(tmp_path), mode="mode0")
    assert _TrackedSource.released == 1


def test_a_failing_storage_report_does_not_skip_the_other_cleanup(monkeypatch, tmp_path):
    log = {}
    _patch(monkeypatch, _frames(3), log)
    _tracked(monkeypatch)

    class _BadReport(_Encoder):
        def get_storage_report(self):
            raise RuntimeError("db locked")

    monkeypatch.setattr(pp, "ROIEncoder", lambda *a, **k: _BadReport(log))
    closed = []

    class _Demo:
        def __init__(self, *a, **k):
            pass

        def write(self, *a, **k):
            pass

        def __getattr__(self, name):
            return lambda *a, **k: closed.append(name) if name == "close" else None

    monkeypatch.setattr(pp, "DemoMetadataWriter", _Demo)
    run_pipeline(input_source="dummy.mp4", camera_id="c", output_dir=str(tmp_path),
                 mode="mode0", demo=True)
    assert _TrackedSource.released == 1
    assert "close" in closed


def test_cli_offers_every_subtractor_method():
    import subprocess
    import sys
    out = subprocess.run([sys.executable, "-m", "surveillance.engine.pipeline.pipeline", "--help"],
                         capture_output=True, text=True).stdout
    assert "GMG" in out
