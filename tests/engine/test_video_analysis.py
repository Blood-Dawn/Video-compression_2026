"""Video analysis: the numbers behind the Metrics page."""

import numpy as np
import pytest

from surveillance.engine.analysis import content, quality, report, summary
from surveillance.media.ffmpeg import ffmpeg_available, ffmpeg_path

needs_ffmpeg = pytest.mark.skipif(not ffmpeg_available(), reason="FFmpeg not installed")


def _frames(sizes, keys=(0,), fps=10.0):
    return [{"t": i / fps, "bytes": b, "type": "I" if i in keys else "P", "key": i in keys}
            for i, b in enumerate(sizes)]


def test_bitrate_per_second_and_peak():
    rates = summary.bitrate(_frames([1000] * 10 + [3000] * 10), 10.0)
    assert rates["per_second"] == [80000, 240000]
    assert rates["mean"] == 160000
    assert rates["peak_to_mean"] == 1.5


def test_short_last_second_does_not_look_like_a_dip_or_spike():
    assert summary.per_second(_frames([1000] * 12), 10.0) == [80000]
    assert summary.per_second(_frames([1000] * 17), 10.0) == [80000, 80000]


def test_gop_spacing_and_type_shares():
    groups = summary.gop(_frames([900, 100, 100, 100] * 3, keys=(0, 4, 8)))
    assert groups["keyframes"] == 3
    assert groups["length"]["max"] == 4
    assert groups["interval_s"]["mean"] == 0.4
    assert groups["types"]["I"]["share_pct"] == 75.0


def test_downsample_keeps_the_spike_and_the_quality_dip():
    n = 5000
    series = {"t": [i / 30 for i in range(n)], "frame_kb": [1.0] * n, "vmaf": [95.0] * n}
    series["frame_kb"][1234] = 80.0
    series["vmaf"][4321] = 12.0
    out = summary.downsample(series, 100)
    assert len(out["t"]) == 100
    assert max(out["frame_kb"]) == 80.0
    assert min(out["vmaf"]) == 12.0


def test_si_ti_of_flat_and_moving_frames():
    flat = np.full((64, 64), 128, np.uint8)
    first = content.measure_frame(flat, None)
    assert first["si"] == 0 and first["ti"] == 0
    half = flat.copy()
    half[:, :32] = 0
    second = content.measure_frame(half, flat)
    assert second["si"] > 0 and second["ti"] == pytest.approx(64.0)


def test_events_find_black_frozen_and_cut():
    row = {"luma": 120.0, "contrast": 40.0, "diff": 3.0}
    rows = [dict(row) for _ in range(100)]
    for r in rows[10:40]:
        r["diff"] = 0.0
    for r in rows[50:60]:
        r.update(luma=2.0, contrast=1.0)
    rows[80]["diff"] = 90.0
    found = content.events(rows, [i / 10 for i in range(100)], 10.0)
    assert found["frozen"] == [[1.0, 4.0]]
    assert found["black"] == [[5.0, 6.0]]
    assert found["scene_cuts"] == [8.0]


def test_different_frame_counts_are_not_compared():
    info = {"width": 64, "height": 64}
    assert quality.not_comparable(info, info, 100, 100) is None
    assert "frames" in quality.not_comparable(info, info, 300, 100)
    assert "resolution" in quality.not_comparable({"width": 32, "height": 64}, info, 1, 1)


def _encode(path, *args):
    import subprocess
    subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=s=320x240:r=15:d=3", "-c:v", "libx264", *args, str(path)],
                   check=True, timeout=120)


@needs_ffmpeg
def test_report_on_a_real_encode(tmp_path):
    source, output = tmp_path / "source.mp4", tmp_path / "small.mp4"
    _encode(source, "-crf", "10")
    _encode(output, "-crf", "40", "-g", "15")
    result = report.analyze(output, source)
    assert result["frames_analyzed"] == 45
    assert result["gop"]["keyframes"] >= 3
    assert result["bitrate"]["mean"] > 0
    assert result["quality_skipped"] is None
    assert 0 < result["quality"]["ssim"]["mean"] < 1
    assert result["quality"]["psnr"]["mean"] > 15
    assert len(result["series"]["si"]) == 45
    assert len(result["frame_table"]["rows"][0]) == len(result["frame_table"]["columns"])
