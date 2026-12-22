"""abort_segment releases the retention guard and the partial file (audit A03-002)."""

from unittest.mock import MagicMock

import pytest

from surveillance.engine.compression import roi_encoder
from surveillance.engine.compression.roi_encoder import ROIEncoder
from surveillance.storage import active_outputs


@pytest.fixture
def encoder(tmp_path, monkeypatch):
    def fake_pipe(args):
        # FFmpeg would have created the output file by now.
        open(next(a for a in args if str(a).endswith(".mp4")), "wb").write(b"partial")
        return MagicMock()

    monkeypatch.setattr(roi_encoder, "_ffmpeg_pipe_process", fake_pipe)
    return ROIEncoder(output_dir=str(tmp_path / "out"), db_path=str(tmp_path / "m.db"))


def test_abort_clears_guard_removes_partial_and_allows_a_new_segment(encoder):
    encoder.begin_segment((16, 16, 3), fps=10.0, camera_id="cam_abort", has_targets=False)
    path = encoder._stream_path
    assert active_outputs.is_active(path) and path.exists()

    encoder.abort_segment()

    assert not active_outputs.is_active(path)
    assert not path.exists()
    encoder.begin_segment((16, 16, 3), fps=10.0, camera_id="cam_abort", has_targets=False)
    encoder.abort_segment()
