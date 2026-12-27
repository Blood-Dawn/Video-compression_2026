"""The codec and CRF a user picks reach FFmpeg, and each clip says what made it."""
import json
import sqlite3
import subprocess

import numpy as np
import pytest

from surveillance.engine.compression import roi_encoder as roi
from surveillance.media.ffmpeg import ffmpeg_path, ffprobe_path

_PROBE_NAME = {"libx264": "h264", "libx265": "hevc", "libsvtav1": "av1", "libaom-av1": "av1"}


@pytest.fixture(autouse=True)
def _fresh_encoder_probe():
    """Leave no cached probe behind for tests that fake FFmpeg."""
    yield
    roi._ENCODER_CACHE.clear()
    roi._USABLE_CACHE.clear()


def _encode(tmp_path, codec, crf, mode="mode0"):
    enc = roi.ROIEncoder(output_dir=str(tmp_path), db_path=str(tmp_path / "metadata.db"),
                         codec=codec, foreground_crf=crf)
    enc.mode = mode
    rng = np.random.default_rng(1)
    frame = rng.integers(0, 255, (180, 320, 3), dtype=np.uint8)
    enc.begin_segment(frame.shape, 15.0, camera_id=f"cam{crf}")
    for i in range(20):
        enc.write_frame(np.roll(frame, i * 3, axis=1))
    out = enc.finish_segment()
    return enc, out["file_path"]


def _probe(path):
    out = subprocess.check_output([ffprobe_path(), "-v", "error", "-show_entries",
                                   "stream=codec_name:format_tags=comment", "-of", "json", path])
    info = json.loads(out)
    return info["streams"][0]["codec_name"], info["format"]["tags"]["comment"]


@pytest.mark.parametrize("codec", list(_PROBE_NAME))
def test_each_software_codec_is_used_and_recorded(tmp_path, codec):
    if not roi._ffmpeg_encoder_usable(codec):
        pytest.skip(f"{codec} is not in this FFmpeg")
    enc, path = _encode(tmp_path, codec, 30, mode="mode2")
    sent = 35 if "av1" in codec else 30
    name, comment = _probe(path)
    assert name == _PROBE_NAME[codec]
    assert comment == f"SVCS codec={codec} crf={sent} mode=mode2"
    conn = sqlite3.connect(tmp_path / "metadata.db")
    row = conn.execute("SELECT mode, codec, codec_requested, crf FROM segments").fetchone()
    conn.close()
    assert row == ("mode2", codec, codec, sent)
    assert enc.codec == codec


@pytest.mark.parametrize("codec", ["libx264", "libsvtav1"])
def test_crf_changes_the_file(tmp_path, codec):
    if not roi._ffmpeg_encoder_usable(codec):
        pytest.skip(f"{codec} is not in this FFmpeg")
    sizes = [_encode(tmp_path / str(crf), codec, crf)[1] for crf in (1, 26, 51)]
    low, mid, high = (len(open(p, "rb").read()) for p in sizes)
    assert low > mid > high


@pytest.mark.parametrize("given, used", [(0, 1), (1, 1), (100, 51)])
def test_crf_is_held_to_what_encoders_accept(tmp_path, given, used):
    enc = roi.ROIEncoder(output_dir=str(tmp_path), db_path=str(tmp_path / "m.db"),
                         codec="libx264", foreground_crf=given)
    assert enc.foreground_crf == used


def test_nvenc_without_a_cap_still_lifts_the_card_ceiling(tmp_path):
    enc = roi.ROIEncoder(output_dir=str(tmp_path), db_path=str(tmp_path / "m.db"), codec="libx264")
    kw = enc._build_output_kwargs(1, 30.0, codec="h264_nvenc")
    assert kw["cq"] == 1 and kw["maxrate"] == f"{roi._NVENC_NO_CAP_KBPS}k"


def test_unusable_codec_records_what_was_asked_and_what_ran(tmp_path, monkeypatch):
    monkeypatch.setattr(roi, "_ffmpeg_encoder_usable", lambda name: False)
    enc, path = _encode(tmp_path, "av1_nvenc", 26)
    assert (enc.codec, enc.codec_requested) == ("libx264", "av1_nvenc")
    assert _probe(path)[1].startswith("SVCS codec=libx264 crf=26")


def test_audio_mux_keeps_the_record(tmp_path):
    src = tmp_path / "src.mp4"
    subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=15:duration=2",
                    "-f", "lavfi", "-i", "sine=duration=2", "-shortest", str(src)], check=True)
    enc = roi.ROIEncoder(output_dir=str(tmp_path), db_path=str(tmp_path / "m.db"), codec="libx264")
    enc.begin_segment((180, 320, 3), 15.0, source_path=str(src))
    for _ in range(15):
        enc.write_frame(np.zeros((180, 320, 3), dtype=np.uint8))
    path = enc.finish_segment()["file_path"]
    assert _probe(path)[1].startswith("SVCS codec=libx264")


def test_old_database_gets_the_columns_when_listed(tmp_path):
    from surveillance.server.routes import files_bp
    db = tmp_path / "metadata.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE segments (id INTEGER PRIMARY KEY, timestamp TEXT, camera_id TEXT,"
                 " target_detected INTEGER, roi_count INTEGER, file_size INTEGER, duration REAL,"
                 " file_path TEXT)")
    conn.execute("INSERT INTO segments VALUES (1,'20260101T000000Z','c',1,0,10,1.0,'a.mp4')")
    conn.commit()
    conn.close()
    filters, params, limit = files_bp._segment_filters({})
    rows = files_bp._query_segment_rows([db], filters, params, limit)
    assert len(rows) == 1 and rows[0][0][-4:] == (None, None, None, None)


def test_start_rejects_crf_outside_the_range():
    from surveillance.server.routes import pipeline_bp
    assert pipeline_bp._crf_or_none({"crf": ""}, "crf") is None
    assert pipeline_bp._crf_or_none({"crf": "51"}, "crf") == 51
    for bad in (0, 52, 100, -1):
        with pytest.raises(ValueError, match="between 1 and 51"):
            pipeline_bp._crf_or_none({"crf": bad}, "crf")


def test_codecs_route_reports_usability_and_the_auto_rule():
    from surveillance.server.app import app
    info = app.test_client().get("/api/codecs").get_json()
    assert info["usable"]["libx264"] is True
    assert info["auto"] == {"mode0": "libx264", "mode1": "libx264",
                            "mode2": "libsvtav1", "mode3": "libsvtav1"}
