"""An AV1 segment that overshoots the bitrate cap is encoded again to fit it.

SVT-AV1 treats ``mbr=`` as a soft limit, so busy footage could come out bigger
than the source it was capped to.
"""

import subprocess

import numpy as np
import pytest

from surveillance.engine.compression import roi_encoder
from surveillance.media.ffmpeg import ffmpeg_path

CAP_KBPS = 3000


def _has_svtav1() -> bool:
    try:
        out = subprocess.run([ffmpeg_path(), "-hide_banner", "-encoders"],
                             capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return "libsvtav1" in out.stdout


pytestmark = pytest.mark.skipif(not _has_svtav1(), reason="ffmpeg has no libsvtav1")


def _encode(tmp_path, cap):
    enc = roi_encoder.ROIEncoder(
        output_dir=str(tmp_path), db_path=str(tmp_path / "m.db"),
        codec="libsvtav1", foreground_crf=20, max_bitrate_kbps=cap)
    rng = np.random.default_rng(1)
    base = rng.integers(40, 200, (240, 320, 3))
    enc.begin_segment((240, 320, 3), fps=15.0, camera_id="cam")
    for _ in range(45):
        # Grain over a still picture: busy, but not pure noise.
        grain = rng.integers(-40, 41, (240, 320, 3))
        enc.write_frame(np.clip(base + grain, 0, 255).astype(np.uint8))
    path = enc.finish_segment()["file_path"]
    seconds = 45 / 15.0
    with open(path, "rb") as fh:
        return len(fh.read()) * 8 / 1000 / seconds, path


def test_capped_segment_fits_the_cap(tmp_path):
    kbps, _ = _encode(tmp_path, CAP_KBPS)
    assert kbps <= CAP_KBPS * 1.1


def test_uncapped_segment_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(roi_encoder, "_reencode_av1",
                        lambda *a, **k: pytest.fail("re-encoded without a cap"))
    kbps, _ = _encode(tmp_path, 0)
    assert kbps > CAP_KBPS


def test_failed_second_pass_keeps_the_first_file(tmp_path, monkeypatch):
    monkeypatch.setattr(roi_encoder, "_reencode_av1", lambda *a, **k: False)
    kbps, path = _encode(tmp_path, CAP_KBPS)
    assert kbps > 0 and path.endswith(".mp4")
    assert not list(tmp_path.rglob("*.cap_tmp.mp4"))
