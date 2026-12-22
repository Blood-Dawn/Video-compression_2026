"""encrypt=True without a credential must refuse to start (audit A01-009)."""

import pytest

from surveillance.engine.pipeline.pipeline import run_pipeline
from tests.engine.test_pipeline_correctness_s01 import _frames, _patch


def test_encrypt_without_credential_raises_before_opening_the_source(monkeypatch, tmp_path):
    _patch(monkeypatch, _frames(3), {})
    opened = []
    import surveillance.engine.pipeline.pipeline as pp
    monkeypatch.setattr(pp, "FrameSource", lambda *a, **k: opened.append(a))
    with pytest.raises(ValueError, match="encrypt"):
        run_pipeline(input_source="dummy.mp4", camera_id="cam", output_dir=str(tmp_path),
                     mode="mode0", encrypt=True)
    assert opened == []
