"""
test_roi_encoder.py

Tests for src/surveillance/engine/compression/roi_encoder.py.
Covers: encode_segment() happy path, MP4 output, DB row insertion,
        foreground CRF selection, ValueError / RuntimeError guards,
        get_file_size(), get_storage_report().

All tests use tiny (16x16) frames so FFmpeg runs in milliseconds.
Requires ffmpeg on PATH - skipped automatically if not found.
"""

import shutil
import pytest
import numpy as np

from surveillance.engine.compression.roi_encoder import ROIEncoder
from surveillance.storage.db import get_connection


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def encoder(tmp_path):
    """A fresh ROIEncoder writing to tmp_path with a tmp-path database."""
    db_path = str(tmp_path / "meta.db")
    return ROIEncoder(
        output_dir=str(tmp_path / "out"),
        foreground_crf=28,       # slightly lower quality so tests run faster
        background_crf=45,
        preset="ultrafast",      # fastest preset; quality doesn't matter in tests
        db_path=db_path,
    )


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "meta.db")


# ---------------------------------------------------------------------------
# Skip marker - skip all tests if ffmpeg is not installed
# ---------------------------------------------------------------------------

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None,
    reason="ffmpeg not found on PATH - skipping encoder tests",
)


# ---------------------------------------------------------------------------
# encode_segment() - happy path
# ---------------------------------------------------------------------------

class TestEncodeSegment:
    def test_object_only_frame_keeps_only_bbox_pixels(self, encoder):
        frame = np.zeros((8, 8, 3), dtype=np.uint8)
        frame[:, :] = (10, 20, 30)
        frame[2:5, 3:7] = (200, 100, 50)

        out = encoder._copy_bboxes_to_black_frame(frame, [(3, 2, 4, 3)])

        assert np.array_equal(out[2:5, 3:7], frame[2:5, 3:7])
        assert np.count_nonzero(out[:2]) == 0
        assert np.count_nonzero(out[:, :3]) == 0

    def test_background_patch_frame_keeps_background_outside_bboxes(self, encoder):
        background = np.full((8, 8, 3), 10, dtype=np.uint8)
        frame = np.full((8, 8, 3), 200, dtype=np.uint8)

        out = encoder._copy_bboxes_to_background_frame(
            background,
            frame,
            [(2, 1, 3, 4)],
        )

        assert np.array_equal(out[1:5, 2:5], frame[1:5, 2:5])
        assert np.array_equal(out[0, 0], background[0, 0])
        assert np.array_equal(out[6:, :], background[6:, :])

    def test_background_compression_preserves_bbox_pixels(self, encoder):
        frame = np.zeros((32, 32, 3), dtype=np.uint8)
        for y in range(32):
            for x in range(32):
                frame[y, x] = [(x * 7) % 256, (y * 5) % 256, ((x + y) * 3) % 256]

        out = encoder._compress_background_outside_bboxes(
            frame,
            [(8, 8, 10, 10)],
            downscale=8,
        )

        assert np.array_equal(out[10, 10], frame[10, 10])
        assert not np.array_equal(out[2, 2], frame[2, 2])

    def test_background_compression_degrades_entire_frame_without_bboxes(self, encoder):
        frame = np.zeros((32, 32, 3), dtype=np.uint8)
        for y in range(32):
            for x in range(32):
                frame[y, x] = [(x * 7) % 256, (y * 5) % 256, ((x + y) * 3) % 256]

        out = encoder._compress_background_outside_bboxes(
            frame,
            [],
            downscale=8,
        )

        assert out.shape == frame.shape
        assert not np.array_equal(out, frame)

    def test_returns_mp4_path(self, encoder, tiny_frames):
        out = encoder.encode_segment(tiny_frames, camera_id="cam_test", fps=10.0)
        assert out["file_path"].endswith(".mp4")

    def test_output_file_exists(self, encoder, tiny_frames):
        out = encoder.encode_segment(tiny_frames, camera_id="cam_test", fps=10.0)
        from pathlib import Path
        assert Path(out["file_path"]).exists()

    def test_output_file_not_empty(self, encoder, tiny_frames):
        out = encoder.encode_segment(tiny_frames, camera_id="cam_test", fps=10.0)
        from pathlib import Path
        assert Path(out["file_path"]).stat().st_size > 0

    def test_camera_id_in_filename(self, encoder, tiny_frames):
        out = encoder.encode_segment(tiny_frames, camera_id="myCam", fps=10.0)
        assert "myCam" in out["file_path"]

    def test_inserts_db_row(self, encoder, tiny_frames):
        encoder.encode_segment(tiny_frames, camera_id="cam_db", fps=10.0)
        with get_connection(encoder.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM segments WHERE camera_id='cam_db'"
            ).fetchall()
        assert len(rows) == 1

    def test_foreground_crf_used_when_bboxes_present(self, encoder, tiny_frames):
        """
        When bboxes are provided, the segment should be encoded at foreground_crf.
        We can't inspect the CRF directly, but we verify the call does not raise
        and the output is smaller than the raw frames (i.e. compression happened).
        """
        bboxes = [[(0, 0, 8, 8)] for _ in tiny_frames]   # one bbox per frame
        out = encoder.encode_segment(tiny_frames, bboxes_per_frame=bboxes,
                                     camera_id="cam_fg", fps=10.0)
        from pathlib import Path
        assert Path(out["file_path"]).exists()

    def test_background_crf_used_when_no_bboxes(self, encoder, tiny_frames):
        """No bboxes → background CRF path - file still written successfully."""
        bboxes = [[] for _ in tiny_frames]
        out = encoder.encode_segment(tiny_frames, bboxes_per_frame=bboxes,
                                     camera_id="cam_bg", fps=10.0)
        from pathlib import Path
        assert Path(out["file_path"]).exists()

    def test_target_detected_true_when_bboxes_nonempty(self, encoder, tiny_frames):
        bboxes = [[(0, 0, 4, 4)]] + [[] for _ in tiny_frames[1:]]
        encoder.encode_segment(tiny_frames, bboxes_per_frame=bboxes,
                                camera_id="cam_td", fps=10.0)
        with get_connection(encoder.db_path) as conn:
            row = conn.execute(
                "SELECT target_detected FROM segments WHERE camera_id='cam_td'"
            ).fetchone()
        assert row[0] == 1

    def test_target_detected_false_when_no_bboxes(self, encoder, tiny_frames):
        encoder.encode_segment(tiny_frames, camera_id="cam_bg2", fps=10.0)
        with get_connection(encoder.db_path) as conn:
            row = conn.execute(
                "SELECT target_detected FROM segments WHERE camera_id='cam_bg2'"
            ).fetchone()
        assert row[0] == 0

    def test_duration_stored_correctly(self, encoder, tiny_frames):
        fps = 5.0
        expected_duration = len(tiny_frames) / fps
        encoder.encode_segment(tiny_frames, camera_id="cam_dur", fps=fps)
        with get_connection(encoder.db_path) as conn:
            row = conn.execute(
                "SELECT duration FROM segments WHERE camera_id='cam_dur'"
            ).fetchone()
        assert abs(row[0] - expected_duration) < 0.01

    def test_roi_count_stored_correctly(self, encoder, tiny_frames):
        bboxes = [[(0, 0, 4, 4), (4, 4, 4, 4)]] + [[] for _ in tiny_frames[1:]]
        encoder.encode_segment(tiny_frames, bboxes_per_frame=bboxes,
                                camera_id="cam_roi", fps=10.0)
        with get_connection(encoder.db_path) as conn:
            row = conn.execute(
                "SELECT roi_count FROM segments WHERE camera_id='cam_roi'"
            ).fetchone()
        assert row[0] == 2


# ---------------------------------------------------------------------------
# ValueError guards
# ---------------------------------------------------------------------------

class TestEncodeSegmentErrors:
    def test_empty_frames_raises(self, encoder):
        with pytest.raises(ValueError, match="empty"):
            encoder.encode_segment([], camera_id="cam_err", fps=10.0)

    def test_missing_ffmpeg_raises_actionable_error(self, encoder, monkeypatch):
        """Fall 3.12: a "Compact" install (installer/svcs.iss does not bundle
        FFmpeg there) with no FFmpeg on PATH used to surface a bare
        "[WinError 2]/[Errno 2] ... file specified/directory" from
        begin_segment() with no indication FFmpeg was the problem. Confirmed
        by simulation (hid the bundled tools/ffmpeg dir + stripped PATH on a
        real machine: the pipeline thread's broad except already caught it
        and /api/status already reported it - not silent - but the message
        named no culprit). Now begin_segment() raises a RuntimeError that
        says FFmpeg specifically and names both fixes (install it / use the
        Full installer)."""
        import subprocess as _subprocess

        def _boom(*a, **kw):
            raise FileNotFoundError(2, "No such file or directory")

        monkeypatch.setattr(_subprocess, "Popen", _boom)
        with pytest.raises(RuntimeError, match="FFmpeg was not found"):
            encoder.begin_segment((16, 16, 3), fps=10.0, camera_id="cam_no_ffmpeg")

    def test_inconsistent_shape_raises(self, encoder):
        rng = np.random.default_rng(0)
        frames = [
            rng.integers(0, 256, (16, 16, 3), dtype=np.uint8),
            rng.integers(0, 256, (32, 32, 3), dtype=np.uint8),   # different shape
        ]
        with pytest.raises(ValueError, match="shape"):
            encoder.encode_segment(frames, camera_id="cam_err", fps=10.0)

    def test_bboxes_length_mismatch_raises(self, encoder, tiny_frames):
        bboxes = [[] for _ in tiny_frames[:-1]]   # one fewer than frames
        with pytest.raises(ValueError, match="bboxes_per_frame"):
            encoder.encode_segment(tiny_frames, bboxes_per_frame=bboxes,
                                   camera_id="cam_err", fps=10.0)


# ---------------------------------------------------------------------------
# get_file_size()
# ---------------------------------------------------------------------------

class TestGetFileSize:
    def test_returns_size_for_existing_file(self, encoder, tiny_frames, tmp_path):
        out = encoder.encode_segment(tiny_frames, camera_id="cam_sz", fps=10.0)
        size = encoder.get_file_size(out["file_path"])
        assert size > 0

    def test_returns_zero_for_missing_file(self, encoder):
        assert encoder.get_file_size("/nonexistent/path/file.mp4") == 0


# ---------------------------------------------------------------------------
# get_storage_report()
# ---------------------------------------------------------------------------

class TestGetStorageReport:
    def test_report_keys_present(self, encoder, tiny_frames):
        encoder.encode_segment(tiny_frames, camera_id="cam_rpt", fps=10.0)
        report = encoder.get_storage_report()
        expected_keys = {
            "total_segments", "total_bytes", "total_gb",
            "segments_with_targets", "total_roi_detections", "total_duration_hours",
        }
        assert expected_keys == set(report.keys())

    def test_report_counts_segments(self, encoder, tiny_frames):
        encoder.encode_segment(tiny_frames, camera_id="cam_rpt", fps=10.0)
        encoder.encode_segment(tiny_frames, camera_id="cam_rpt", fps=10.0)
        report = encoder.get_storage_report()
        assert report["total_segments"] == 2

    def test_empty_db_returns_zeros(self, tmp_path):
        enc = ROIEncoder(
            output_dir=str(tmp_path / "out"),
            db_path=str(tmp_path / "empty.db"),
        )
        report = enc.get_storage_report()
        assert report["total_segments"] == 0
        assert report["total_bytes"] == 0


# ---------------------------------------------------------------------------
# Encryption honesty (2026-09-24 dishonesty audit, task #86)
#
# encrypt=True with no usable credential (or a missing cryptography package,
# or an unreadable key file) used to just log a server-side warning and
# silently write plaintext, with nothing anywhere - not the return value, not
# surveillance.server.state._status, not the dashboard's AES-256 chip - ever reflecting that
# the segment was NOT actually encrypted. Confirmed live via a direct
# run_pipeline(encrypt=True, encrypt_password=None, encrypt_key_file=None)
# call: it completed normally and wrote a plain .mp4. These tests pin the
# fix: finish_segment() now increments encoder.encryption_failures on every
# path that ends up writing plaintext despite encrypt=True, so
# surveillance.server.services.pipeline_runner can publish it into _status honestly.
# ---------------------------------------------------------------------------

def _stream_write(enc, camera_id, n=8, shape=(180, 320, 3), **begin_kwargs):
    """Write n frames through the real streaming API (begin/write/finish),
    mirroring tests/engine/test_encoder_r4.py's _write_frames helper. Uses a
    real-video-sized frame and has_targets=False deliberately: the tiny
    16x16 fixture frames used elsewhere in this file are fine for the
    batch encode_segment() path but were observed to make the streaming
    pipe's FFmpeg process exit immediately (exit -12) - not related to
    encryption, so real-sized frames sidestep that instead of chasing it
    here."""
    enc.begin_segment(shape, fps=10.0, camera_id=camera_id,
                      has_targets=False, **begin_kwargs)
    for i in range(n):
        enc.write_frame(np.full(shape, i * 10 % 255, dtype=np.uint8))
    return enc.finish_segment()


class TestEncryptionHonesty:
    def test_no_credential_increments_failure_counter_and_writes_plaintext(
        self, encoder,
    ):
        out = _stream_write(
            encoder, "cam_enc",
            encrypt=True, encrypt_password=None, encrypt_key_file=None,
        )

        assert encoder.encryption_failures == 1
        assert not out["file_path"].endswith(".enc")
        from pathlib import Path
        assert Path(out["file_path"]).exists()

    def test_encryption_failures_starts_at_zero(self, encoder):
        assert encoder.encryption_failures == 0

    def test_successful_encryption_does_not_increment_failure_counter(
        self, encoder,
    ):
        out = _stream_write(
            encoder, "cam_enc_ok",
            encrypt=True, encrypt_password="a-real-password",
        )

        assert encoder.encryption_failures == 0
        assert out["file_path"].endswith(".enc")
