"""
test_pipeline.py

Unit tests for src/surveillance/engine/pipeline/pipeline.py.
Covers:
  - EOF behavior when the video ends exactly on a full segment boundary
  - No extra final partial-segment encode when zero leftover frames remain
  - mode1 buffers only frames with detected foreground regions
  - Storage reporting still runs on exit

These tests use monkeypatch with lightweight dummy classes so they run fast
and do not depend on real video files, OpenCV capture devices, or FFmpeg.
"""

import numpy as np
import pytest

from surveillance.engine.pipeline.pipeline import (
    run_pipeline,
    _time_of_day_from_brightness,
    _compensate_camera_motion,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class DummyFrameSource:
    """
    Minimal fake FrameSource that returns a fixed list of frames and then EOF.

    Exposes the same attributes run_pipeline expects:
      - fps
      - width
      - height
      - read()
      - release()
      - get_warmup_frames()
    """
    def __init__(self, frames, fps=10.0, width=16, height=16):
        self.frames = frames
        self.index = 0
        self.fps = fps
        self.width = width
        self.height = height

    def read(self):
        if self.index < len(self.frames):
            frame = self.frames[self.index]
            self.index += 1
            return True, frame
        return False, None

    def release(self):
        pass

    def get_warmup_frames(self, fallback):
        return 0


class DummyRegion:
    """Minimal stand-in for ForegroundRegion used by pipeline serialization."""
    # Match the attributes accessed by pipeline.py (color, centroid, enhance checks)
    x: int = 0
    y: int = 0
    w: int = 4
    h: int = 4

    def __init__(self, x=0, y=0, w=4, h=4):
        self.x = x
        self.y = y
        self.w = w
        self.h = h

    def to_tuple(self):
        return (self.x, self.y, self.w, self.h)


class DummySubtractor:
    """
    Fake BackgroundSubtractor.

    Always reports one foreground region so mode0 buffers frames and the
    pipeline reaches the full-segment encode path deterministically.
    """
    def __init__(self, *args, **kwargs):
        pass

    def apply(self, frame):
        return np.zeros((frame.shape[0], frame.shape[1]), dtype=np.uint8)

    def get_foreground_regions(self, mask):
        return [DummyRegion()]

    def draw_regions(self, frame, regions):
        return frame


class DummyEncoder:
    """
    Fake ROIEncoder that records calls without writing any files.
    Implements the streaming API: begin_segment / write_frame / finish_segment / abort_segment.
    """
    def __init__(self, call_log, *args, **kwargs):
        self.call_log = call_log
        self._open = False

    def begin_segment(self, frame_shape, fps, camera_id="cam_unknown",
                      has_targets=True, object_type="unknown", source_path=None,
                      **kwargs):
        self._open = True

    def write_frame(self, frame, boxes=None, background_frame=None,
                    object_only=False, mode_label="", draw_roi_boxes=None,
                    measure_sharpness=True, compress_background=False, **kwargs):
        pass

    def abort_segment(self):
        self._open = False

    def finish_segment(self, timeout=30.0, **kwargs):
        self._open = False
        self.call_log["encode_segment"] += 1
        return {
            "file_path": f"dummy_segment_{self.call_log['encode_segment']}.mp4",
            "avg_sharpness": None,
            "sharpness_label": None,
        }

    def get_storage_report(self):
        self.call_log["get_storage_report"] += 1
        return {"total_segments": self.call_log["encode_segment"]}


class SequenceSubtractor:
    """
    Fake BackgroundSubtractor that returns a predefined sequence of region lists.

    This lets tests control exactly which frames count as 'event' frames.
    """
    def __init__(self, regions_per_frame, *args, **kwargs):
        self.regions_per_frame = regions_per_frame
        self.index = 0

    def apply(self, frame):
        return np.zeros((frame.shape[0], frame.shape[1]), dtype=np.uint8)

    def get_foreground_regions(self, mask):
        regions = self.regions_per_frame[self.index]
        self.index += 1
        return regions

    def draw_regions(self, frame, regions):
        return frame


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def exact_segment_frames():
    """
    20 frames total.

    With fps=10 and segment_seconds=2, this is exactly one full segment,
    so EOF should occur with zero leftover frames.
    """
    rng = np.random.default_rng(123)
    return [
        rng.integers(0, 256, (16, 16, 3), dtype=np.uint8)
        for _ in range(20)
    ]


@pytest.fixture
def mixed_event_frames():
    """
    Six frames total.

    Used to verify that mode1 buffers only frames with detected foreground
    regions and skips non-event frames.
    """
    rng = np.random.default_rng(456)
    return [
        rng.integers(0, 256, (16, 16, 3), dtype=np.uint8)
        for _ in range(6)
    ]



# ---------------------------------------------------------------------------
# EOF / segment-boundary behavior
# ---------------------------------------------------------------------------

class TestEOFBoundaryBehavior:
    def test_mode0_does_not_compress_background(
        self, monkeypatch, tmp_path, exact_segment_frames
    ):
        calls = {
            "encode_segment": 0,
            "get_storage_report": 0,
            "compress_background": None,
        }

        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.FrameSource",
            lambda *_args, **_kwargs: DummyFrameSource(exact_segment_frames)
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.BackgroundSubtractor",
            DummySubtractor
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.initialize_database",
            lambda *_args, **_kwargs: None
        )

        class RecordingEncoder(DummyEncoder):
            def write_frame(self, frame, boxes=None, background_frame=None,
                            object_only=False, mode_label="", draw_roi_boxes=None,
                            measure_sharpness=True, compress_background=False, **kwargs):
                if calls["compress_background"] is None:
                    calls["compress_background"] = compress_background

        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.ROIEncoder",
            lambda *args, **kwargs: RecordingEncoder(calls, *args, **kwargs)
        )

        run_pipeline(
            input_source="dummy.mp4",
            camera_id="cam_test",
            output_dir=str(tmp_path),
            segment_seconds=2,
            bg_method="MOG2",
            mode="mode0",
            show_preview=False,
            warmup_frames=0,
        )

        # 2026-10-01: mode0 must stay visually unchanged (just compress it,
        # do not alter how it looks), so run_pipeline() must never ask
        # write_frame() to run the background blur for mode0 anymore.
        assert calls["compress_background"] is False

    def test_no_extra_partial_encode_when_video_ends_on_exact_segment_boundary(
        self, monkeypatch, tmp_path, exact_segment_frames
    ):
        """
        If the source ends exactly on a full segment boundary, run_pipeline()
        should perform the normal full-segment encode only once and must not
        perform a second EOF partial-segment encode.

        Cleanup/reporting should still run even though there are zero leftover
        buffered frames at shutdown.
        """
        calls = {
            "encode_segment": 0,
            "get_storage_report": 0,
        }

        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.FrameSource",
            lambda *_args, **_kwargs: DummyFrameSource(exact_segment_frames)
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.BackgroundSubtractor",
            DummySubtractor
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.ROIEncoder",
            lambda *args, **kwargs: DummyEncoder(calls, *args, **kwargs)
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.initialize_database",
            lambda *_args, **_kwargs: None
        )


        run_pipeline(
            input_source="dummy.mp4",
            camera_id="cam_test",
            output_dir=str(tmp_path),
            segment_seconds=2,
            bg_method="MOG2",
            show_preview=False,
            warmup_frames=0,
        )

        # One normal full-segment encode, no extra EOF partial encode.
        assert calls["encode_segment"] == 1

        # Cleanup/reporting should still run with zero leftover frames.
        assert calls["get_storage_report"] == 1


# ---------------------------------------------------------------------------
# mode1 behavior
# ---------------------------------------------------------------------------

class TestMode1Behavior:
    def test_mode1_buffers_only_frames_with_foreground_regions(
        self, monkeypatch, tmp_path, mixed_event_frames
    ):
        """
        In mode1, run_pipeline() should only buffer frames that have detected
        foreground regions and skip non-event frames.

        Given six input frames where only three contain regions, the encoder
        should receive exactly three frames and three bbox entries.
        """
        calls = {
            "encode_segment": 0,
            "get_storage_report": 0,
            "encoded_frame_count": None,
            "encoded_bboxes_count": None,
            "compress_background": None,
        }

        # Event pattern across 6 frames: skip, keep, skip, keep, skip, keep
        regions_per_frame = [
            [],
            [DummyRegion()],
            [],
            [DummyRegion()],
            [],
            [DummyRegion()],
        ]

        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.FrameSource",
            lambda *_args, **_kwargs: DummyFrameSource(
                mixed_event_frames, fps=10.0, width=16, height=16
            )
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.BackgroundSubtractor",
            lambda *args, **kwargs: SequenceSubtractor(regions_per_frame, *args, **kwargs)
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.initialize_database",
            lambda *_args, **_kwargs: None
        )

        class RecordingEncoder:
            def __init__(self, *args, **kwargs):
                self._frame_count = 0
                self._bbox_count = 0

            def begin_segment(self, frame_shape, fps, camera_id="cam_unknown",
                              has_targets=True, object_type="unknown", source_path=None,
                              **kwargs):
                self._frame_count = 0
                self._bbox_count = 0

            def write_frame(self, frame, boxes=None, background_frame=None,
                            object_only=False, mode_label="", draw_roi_boxes=None,
                            measure_sharpness=True, compress_background=False, **kwargs):
                self._frame_count += 1
                self._bbox_count += 1  # one bboxes_per_frame entry per write_frame call
                if calls["compress_background"] is None:
                    calls["compress_background"] = compress_background

            def abort_segment(self):
                pass

            def finish_segment(self, timeout=30.0, **kwargs):
                calls["encode_segment"] += 1
                calls["encoded_frame_count"] = self._frame_count
                calls["encoded_bboxes_count"] = self._bbox_count
                return {
                    "file_path": "dummy_mode1.mp4",
                    "avg_sharpness": None,
                    "sharpness_label": None,
                }

            def get_storage_report(self):
                calls["get_storage_report"] += 1
                return {"total_segments": calls["encode_segment"]}

        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.ROIEncoder",
            RecordingEncoder
        )

        run_pipeline(
            input_source="dummy.mp4",
            camera_id="cam_test",
            output_dir=str(tmp_path),
            segment_seconds=60,
            bg_method="MOG2",
            mode="mode1",
            show_preview=False,
            warmup_frames=0,
        )

        # No full segment boundary is reached, so a single final partial encode
        # should occur with only the 3 event frames.
        assert calls["encode_segment"] == 1
        assert calls["encoded_frame_count"] == 3
        assert calls["encoded_bboxes_count"] == 3
        assert calls["compress_background"] is False
        assert calls["get_storage_report"] == 1


# ---------------------------------------------------------------------------
# mode2 behavior
# ---------------------------------------------------------------------------

class TestMode2Behavior:
    def test_mode2_uses_compression_oriented_encoder_settings(
        self, monkeypatch, tmp_path
    ):
        encoder_kwargs = {}
        frames = [np.full((16, 16, 3), 1, dtype=np.uint8)]
        regions_per_frame = [[DummyRegion()]]

        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.FrameSource",
            lambda *_args, **_kwargs: DummyFrameSource(
                frames, fps=2.0, width=16, height=16
            )
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.BackgroundSubtractor",
            lambda *args, **kwargs: SequenceSubtractor(regions_per_frame, *args, **kwargs)
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.initialize_database",
            lambda *_args, **_kwargs: None
        )

        class RecordingEncoder(DummyEncoder):
            def __init__(self, *args, **kwargs):
                encoder_kwargs.update(kwargs)
                super().__init__({"encode_segment": 0, "get_storage_report": 0}, *args, **kwargs)

        monkeypatch.setattr("surveillance.engine.pipeline.pipeline.ROIEncoder", RecordingEncoder)

        run_pipeline(
            input_source="dummy.mp4",
            camera_id="cam_test",
            output_dir=str(tmp_path),
            segment_seconds=60,
            bg_method="MOG2",
            mode="mode2",
            show_preview=False,
            warmup_frames=0,
        )

        # mode2 uses ultrafast (per-frame compositing is CPU-heavy) and a
        # compression-oriented CRF 23 (mode0/1=18 < mode2=23 < mode3=38).
        assert encoder_kwargs["preset"] == "ultrafast"
        assert encoder_kwargs["foreground_crf"] == 23

    def test_mode2_uses_background_only_after_two_clean_seconds(
        self, monkeypatch, tmp_path
    ):
        calls = {
            "encode_segment": 0,
            "background_values": [],
            "object_only": [],
            "encoded_frame_counts": [],
        }

        frames = [
            np.full((16, 16, 3), value, dtype=np.uint8)
            for value in range(9)
        ]
        regions_per_frame = [
            [],
            [],
            [],
            [DummyRegion()],
            [],
            [],
            [],
            [],
            [DummyRegion()],
        ]

        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.FrameSource",
            lambda *_args, **_kwargs: DummyFrameSource(
                frames, fps=2.0, width=16, height=16
            )
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.BackgroundSubtractor",
            lambda *args, **kwargs: SequenceSubtractor(regions_per_frame, *args, **kwargs)
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.initialize_database",
            lambda *_args, **_kwargs: None
        )

        class RecordingEncoder:
            def __init__(self, *args, **kwargs):
                self._frame_count = 0
                self._object_only = None
                self._background_val = None

            def begin_segment(self, frame_shape, fps, camera_id="cam_unknown",
                              has_targets=True, object_type="unknown", source_path=None,
                              **kwargs):
                self._frame_count = 0
                self._object_only = None
                self._background_val = None

            def write_frame(self, frame, boxes=None, background_frame=None,
                            object_only=False, mode_label="", draw_roi_boxes=None,
                            measure_sharpness=True, compress_background=False, **kwargs):
                self._frame_count += 1
                # Capture the first frame's object_only and background value
                if self._object_only is None:
                    self._object_only = object_only
                if self._background_val is None:
                    self._background_val = (
                        None if background_frame is None
                        else int(background_frame[0, 0, 0])
                    )

            def abort_segment(self):
                pass

            def finish_segment(self, timeout=30.0, **kwargs):
                calls["encode_segment"] += 1
                calls["encoded_frame_counts"].append(self._frame_count)
                calls["object_only"].append(self._object_only)
                calls["background_values"].append(self._background_val)
                return {
                    "file_path": f"mode2_patch_{calls['encode_segment']}.mp4",
                    "avg_sharpness": None,
                    "sharpness_label": None,
                }

            def get_storage_report(self):
                return {"total_segments": calls["encode_segment"]}

        monkeypatch.setattr("surveillance.engine.pipeline.pipeline.ROIEncoder", RecordingEncoder)

        run_pipeline(
            input_source="dummy.mp4",
            camera_id="cam_test",
            output_dir=str(tmp_path),
            segment_seconds=0.5,
            bg_method="MOG2",
            mode="mode2",
            show_preview=False,
            warmup_frames=0,
            mode2_clean_seconds=2.0,
        )

        # Mode 2 keeps every frame now (one frame per segment at this tiny
        # segment length), so there is one segment per source frame.
        assert calls["encode_segment"] == 9
        assert calls["encoded_frame_counts"] == [1] * 9
        assert calls["object_only"] == [False] * 9
        # The plate only refreshes once a clean stretch of 2 s has ended: the
        # last frame's segment starts from the plate learned in frames 4 to 7.
        assert calls["background_values"] == [0] * 8 + [4]

    def test_mode2_does_not_learn_clean_background_during_first_second_after_warmup(
        self, monkeypatch, tmp_path
    ):
        calls = {
            "encode_segment": 0,
            "background_values": [],
        }

        frames = [
            np.full((16, 16, 3), value, dtype=np.uint8)
            for value in range(3)
        ]
        regions_per_frame = [
            [],
            [],
            [DummyRegion()],
        ]

        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.FrameSource",
            lambda *_args, **_kwargs: DummyFrameSource(
                frames, fps=2.0, width=16, height=16
            )
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.BackgroundSubtractor",
            lambda *args, **kwargs: SequenceSubtractor(regions_per_frame, *args, **kwargs)
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.initialize_database",
            lambda *_args, **_kwargs: None
        )

        class RecordingEncoder:
            def __init__(self, *args, **kwargs):
                self._background_val = None

            def begin_segment(self, frame_shape, fps, camera_id="cam_unknown",
                              has_targets=True, object_type="unknown", source_path=None,
                              **kwargs):  # absorb encrypt/encrypt_password/encrypt_key_file
                self._background_val = None

            def write_frame(self, frame, boxes=None, background_frame=None,
                            object_only=False, mode_label="", draw_roi_boxes=None,
                            measure_sharpness=True, compress_background=False, **kwargs):
                if self._background_val is None:
                    self._background_val = (
                        None if background_frame is None
                        else int(background_frame[0, 0, 0])
                    )

            def abort_segment(self):
                pass

            def finish_segment(self, timeout=30.0, **kwargs):  # absorb object_classes/scene_type/etc.
                calls["encode_segment"] += 1
                calls["background_values"].append(self._background_val)
                return {
                    "file_path": f"mode2_patch_{calls['encode_segment']}.mp4",
                    "avg_sharpness": None,
                    "sharpness_label": None,
                }

            def get_storage_report(self):
                return {"total_segments": calls["encode_segment"]}

        monkeypatch.setattr("surveillance.engine.pipeline.pipeline.ROIEncoder", RecordingEncoder)

        run_pipeline(
            input_source="dummy.mp4",
            camera_id="cam_test",
            output_dir=str(tmp_path),
            segment_seconds=60,
            bg_method="MOG2",
            mode="mode2",
            show_preview=False,
            warmup_frames=0,
            mode2_clean_seconds=1.0,
        )

        assert calls["encode_segment"] == 1
        assert calls["background_values"] == [0]

    def test_mode2_refreshes_active_segment_background_after_clean_skip_gap(
        self, monkeypatch, tmp_path
    ):
        calls = {
            "encode_segment": 0,
            "background_values_per_write": [],
        }

        frames = [
            np.full((16, 16, 3), value, dtype=np.uint8)
            for value in range(11)
        ]
        regions_per_frame = [
            [DummyRegion()],
            [],
            [],
            [],
            [],
            [],
            [],
            [],
            [],
            [DummyRegion()],
            [DummyRegion()],
        ]

        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.FrameSource",
            lambda *_args, **_kwargs: DummyFrameSource(
                frames, fps=2.0, width=16, height=16
            )
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.BackgroundSubtractor",
            lambda *args, **kwargs: SequenceSubtractor(regions_per_frame, *args, **kwargs)
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.initialize_database",
            lambda *_args, **_kwargs: None
        )

        class RecordingEncoder:
            def __init__(self, *args, **kwargs):
                pass

            def begin_segment(self, frame_shape, fps, camera_id="cam_unknown",
                              has_targets=True, object_type="unknown", source_path=None,
                              **kwargs):  # absorb encrypt/encrypt_password/encrypt_key_file
                pass

            def write_frame(self, frame, boxes=None, background_frame=None,
                            object_only=False, mode_label="", draw_roi_boxes=None,
                            measure_sharpness=True, compress_background=False, **kwargs):
                calls["background_values_per_write"].append(
                    None if background_frame is None
                    else int(background_frame[0, 0, 0])
                )

            def abort_segment(self):
                pass

            def finish_segment(self, timeout=30.0, **kwargs):  # absorb object_classes/scene_type/etc.
                calls["encode_segment"] += 1
                return {
                    "file_path": f"mode2_patch_{calls['encode_segment']}.mp4",
                    "avg_sharpness": None,
                    "sharpness_label": None,
                }

            def get_storage_report(self):
                return {"total_segments": calls["encode_segment"]}

        monkeypatch.setattr("surveillance.engine.pipeline.pipeline.ROIEncoder", RecordingEncoder)

        run_pipeline(
            input_source="dummy.mp4",
            camera_id="cam_test",
            output_dir=str(tmp_path),
            segment_seconds=60,
            bg_method="MOG2",
            mode="mode2",
            show_preview=False,
            warmup_frames=0,
            mode2_clean_seconds=1.0,
        )

        assert calls["encode_segment"] == 1
        # Every frame is written. The plate refreshes when the first target
        # arrives after the clean gap (frame 9), so frames 9 and 10 get 5.
        assert calls["background_values_per_write"] == [0] * 9 + [5, 5]


# ---------------------------------------------------------------------------
# mode3 behavior
# ---------------------------------------------------------------------------

class TestMode3Behavior:
    def test_mode3_encodes_object_only_mp4_segments_with_compression_settings(
        self, monkeypatch, tmp_path, mixed_event_frames
    ):
        calls = {
            "encode_segment": 0,
            "get_storage_report": 0,
            "encoded_frame_count": None,
            "encoded_bboxes_count": None,
            "object_only": None,
            "init_kwargs": None,
            "source_path": "unset",
        }

        regions_per_frame = [
            [],
            [DummyRegion()],
            [],
            [DummyRegion()],
            [],
            [DummyRegion()],
        ]

        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.FrameSource",
            lambda *_args, **_kwargs: DummyFrameSource(
                mixed_event_frames, fps=10.0, width=16, height=16
            )
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.BackgroundSubtractor",
            lambda *args, **kwargs: SequenceSubtractor(regions_per_frame, *args, **kwargs)
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.initialize_database",
            lambda *_args, **_kwargs: None
        )

        class RecordingEncoder:
            def __init__(self, *args, **kwargs):
                calls["init_kwargs"] = kwargs
                self._frame_count = 0
                self._bbox_count = 0
                self._object_only = None

            def begin_segment(self, frame_shape, fps, camera_id="cam_unknown",
                              has_targets=True, object_type="unknown", source_path=None,
                              **kwargs):
                self._frame_count = 0
                self._bbox_count = 0
                self._object_only = None
                calls["source_path"] = source_path

            def write_frame(self, frame, boxes=None, background_frame=None,
                            object_only=False, mode_label="", draw_roi_boxes=None,
                            measure_sharpness=True, compress_background=False, **kwargs):
                self._frame_count += 1
                self._bbox_count += len(boxes or [])
                if self._object_only is None:
                    self._object_only = object_only

            def abort_segment(self):
                pass

            def finish_segment(self, timeout=30.0, **kwargs):
                calls["encode_segment"] += 1
                calls["encoded_frame_count"] = self._frame_count
                calls["encoded_bboxes_count"] = self._bbox_count
                calls["object_only"] = self._object_only
                return {
                    "file_path": "mode3_object_only.mp4",
                    "avg_sharpness": None,
                    "sharpness_label": None,
                }

            def get_storage_report(self):
                calls["get_storage_report"] += 1
                return {"total_segments": calls["encode_segment"]}

        # Mode 3 now routes back through ROIEncoder with object_only=True
        # and a higher CRF (default 38). The sparse per-object encoder was
        # removed 2026-05-02 because it produced multiple files per segment
        # which wasn't what the brief asked for.
        # Author: Bloodawn (KheivenD)
        monkeypatch.setattr("surveillance.engine.pipeline.pipeline.ROIEncoder", RecordingEncoder)

        run_pipeline(
            input_source="dummy.mp4",
            camera_id="cam_test",
            output_dir=str(tmp_path),
            segment_seconds=60,
            bg_method="MOG2",
            mode="mode3",
            show_preview=False,
            warmup_frames=0,
        )

        # Mode 3 contract: object_only=True is passed on every write_frame,
        # the encoder is called once per segment, and only the 3 frames with
        # an object made it through (empty frames would be plain black, so
        # mode3 drops them), each with a bounding box.
        assert calls["encode_segment"] == 1
        assert calls["encoded_frame_count"] == 3
        assert calls["encoded_bboxes_count"] == 3
        assert calls["object_only"] is True
        # mode3 uses ultrafast (CPU) and the most aggressive CRF 38
        # (mode0/1=18 < mode2=23 < mode3=38).
        assert calls["init_kwargs"]["preset"] == "ultrafast"
        assert calls["init_kwargs"]["foreground_crf"] == 38
        # run_pipeline now forwards the input source for provenance.
        assert calls["source_path"] == "dummy.mp4"
        assert calls["get_storage_report"] == 1


class TestPerModeCodec:
    """TASK 1.6: run_pipeline resolves the codec per-mode when the caller passes
    no explicit codec (None / "auto"): mode0/mode1 -> H.264 (libx264),
    mode2/mode3 -> AV1 (libsvtav1). An explicit codec always wins. H.265 is
    never chosen. Author: Bloodawn (KheivenD), 2026-06-02."""

    def _run_capture_codec(self, monkeypatch, tmp_path, mode, codec):
        encoder_kwargs = {}
        frames = [np.full((16, 16, 3), 1, dtype=np.uint8)]
        regions_per_frame = [[DummyRegion()]]
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.FrameSource",
            lambda *_a, **_k: DummyFrameSource(frames, fps=2.0, width=16, height=16),
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.BackgroundSubtractor",
            lambda *a, **k: SequenceSubtractor(regions_per_frame, *a, **k),
        )
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.initialize_database", lambda *_a, **_k: None
        )

        class RecordingEncoder(DummyEncoder):
            def __init__(self, *args, **kwargs):
                encoder_kwargs.update(kwargs)
                super().__init__(
                    {"encode_segment": 0, "get_storage_report": 0}, *args, **kwargs
                )

        monkeypatch.setattr("surveillance.engine.pipeline.pipeline.ROIEncoder", RecordingEncoder)
        run_pipeline(
            input_source="dummy.mp4",
            camera_id="cam_test",
            output_dir=str(tmp_path),
            segment_seconds=60,
            bg_method="MOG2",
            mode=mode,
            show_preview=False,
            warmup_frames=0,
            codec=codec,
        )
        return encoder_kwargs.get("codec")

    @pytest.mark.parametrize(
        "mode,expected",
        [("mode0", "libx264"), ("mode1", "libx264"),
         ("mode2", "libsvtav1"), ("mode3", "libsvtav1")],
    )
    def test_auto_codec_resolves_per_mode(self, monkeypatch, tmp_path, mode, expected):
        # codec=None means "auto" -> per-mode default.
        assert self._run_capture_codec(monkeypatch, tmp_path, mode, None) == expected

    @pytest.mark.parametrize(
        "mode,expected",
        [("mode0", "libx264"), ("mode2", "libsvtav1")],
    )
    def test_auto_string_resolves_per_mode(self, monkeypatch, tmp_path, mode, expected):
        # the GUI passes the literal "auto"; it resolves the same way as None.
        assert self._run_capture_codec(monkeypatch, tmp_path, mode, "auto") == expected

    def test_explicit_codec_overrides_per_mode_default(self, monkeypatch, tmp_path):
        # mode2 would auto-pick AV1; an explicit libx264 must win.
        assert self._run_capture_codec(monkeypatch, tmp_path, "mode2", "libx264") == "libx264"
        # mode0 would auto-pick H.264; an explicit libsvtav1 must win.
        assert self._run_capture_codec(monkeypatch, tmp_path, "mode0", "libsvtav1") == "libsvtav1"


# ---------------------------------------------------------------------------
# Auto bitrate cap (2026-09 bug report: compression could make a file bigger
# than the source - see pipeline.py's rationale next to max_bitrate_kbps).
# ---------------------------------------------------------------------------

class DummyFrameSourceWithTotal(DummyFrameSource):
    """DummyFrameSource that also reports total_frames, which run_pipeline
    reads via getattr(src, "total_frames", 0) to work out the source's own
    duration (and, from that, its own average bitrate)."""

    def __init__(self, frames, total_frames, fps=10.0, width=16, height=16):
        super().__init__(frames, fps=fps, width=width, height=height)
        self.total_frames = total_frames


class TestAutoBitrateCap:
    def _run(self, monkeypatch, tmp_path, mode, source_bytes, total_frames,
              fps, max_bitrate_kbps=0):
        source = tmp_path / "source.mp4"
        source.write_bytes(b"\x00" * source_bytes)

        encoder_kwargs = {}
        frames = [np.full((16, 16, 3), 1, dtype=np.uint8)]

        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.FrameSource",
            lambda *_a, **_k: DummyFrameSourceWithTotal(
                frames, total_frames=total_frames, fps=fps, width=16, height=16,
            ),
        )
        monkeypatch.setattr("surveillance.engine.pipeline.pipeline.BackgroundSubtractor", DummySubtractor)
        monkeypatch.setattr("surveillance.engine.pipeline.pipeline.initialize_database", lambda *_a, **_k: None)

        class RecordingEncoder(DummyEncoder):
            def __init__(self, *args, **kwargs):
                encoder_kwargs.update(kwargs)
                super().__init__({"encode_segment": 0, "get_storage_report": 0}, *args, **kwargs)

        monkeypatch.setattr("surveillance.engine.pipeline.pipeline.ROIEncoder", RecordingEncoder)

        run_pipeline(
            input_source=str(source),
            camera_id="cam_test",
            output_dir=str(tmp_path / "out"),
            segment_seconds=60,
            bg_method="MOG2",
            mode=mode,
            show_preview=False,
            warmup_frames=0,
            codec="libx264",
            max_bitrate_kbps=max_bitrate_kbps,
        )
        return encoder_kwargs.get("max_bitrate_kbps")

    def test_uncapped_default_is_replaced_with_source_bitrate(self, monkeypatch, tmp_path):
        # 1,000,000 bytes over 10s (100 frames @ 10fps) = 800 kbps.
        cap = self._run(
            monkeypatch, tmp_path, mode="mode1",
            source_bytes=1_000_000, total_frames=100, fps=10.0,
        )
        assert cap == 800

    def test_mode0_is_capped_at_the_source_bitrate(self, monkeypatch, tmp_path):
        # A corpus run saw a Mode 0 file twice the size of its source, so
        # Mode 0 gets the same safety cap as the other modes.
        cap = self._run(
            monkeypatch, tmp_path, mode="mode0",
            source_bytes=1_000_000, total_frames=100, fps=10.0,
        )
        assert cap == 800

    def test_explicit_cap_is_never_overridden(self, monkeypatch, tmp_path):
        # Even though the source's own rate (800 kbps) is lower, an explicit
        # caller-supplied cap always wins.
        cap = self._run(
            monkeypatch, tmp_path, mode="mode1",
            source_bytes=1_000_000, total_frames=100, fps=10.0,
            max_bitrate_kbps=5000,
        )
        assert cap == 5000

    def test_a_higher_explicit_cap_above_source_rate_still_wins(self, monkeypatch, tmp_path):
        # An explicit cap ABOVE the source's rate is still the caller's
        # choice to honor, not something to silently lower further.
        cap = self._run(
            monkeypatch, tmp_path, mode="mode2",
            source_bytes=1_000_000, total_frames=100, fps=10.0,
            max_bitrate_kbps=50_000,
        )
        assert cap == 50_000

    def test_missing_source_file_leaves_it_uncapped(self, monkeypatch, tmp_path):
        # A live source (camera index / rtsp URL) has no file to measure;
        # the cap must not blow up or apply for a path that doesn't exist.
        encoder_kwargs = {}
        frames = [np.full((16, 16, 3), 1, dtype=np.uint8)]
        monkeypatch.setattr(
            "surveillance.engine.pipeline.pipeline.FrameSource",
            lambda *_a, **_k: DummyFrameSourceWithTotal(
                frames, total_frames=100, fps=10.0, width=16, height=16,
            ),
        )
        monkeypatch.setattr("surveillance.engine.pipeline.pipeline.BackgroundSubtractor", DummySubtractor)
        monkeypatch.setattr("surveillance.engine.pipeline.pipeline.initialize_database", lambda *_a, **_k: None)

        class RecordingEncoder(DummyEncoder):
            def __init__(self, *args, **kwargs):
                encoder_kwargs.update(kwargs)
                super().__init__({"encode_segment": 0, "get_storage_report": 0}, *args, **kwargs)

        monkeypatch.setattr("surveillance.engine.pipeline.pipeline.ROIEncoder", RecordingEncoder)

        run_pipeline(
            input_source=0,   # camera index, not a file
            camera_id="cam_test",
            output_dir=str(tmp_path / "out"),
            segment_seconds=60,
            bg_method="MOG2",
            mode="mode1",
            show_preview=False,
            warmup_frames=0,
            codec="libx264",
        )
        assert encoder_kwargs.get("max_bitrate_kbps") == 0


# ---------------------------------------------------------------------------
# Real, content-based time-of-day (replaces the old wall-clock-hour bug:
# a bright daytime clip processed at 2am used to be tagged "night" no
# matter what was on screen).
# ---------------------------------------------------------------------------

class TestTimeOfDayFromBrightness:
    def test_bright_samples_are_day(self):
        assert _time_of_day_from_brightness([180.0, 190.0, 175.0]) == "day"

    def test_dark_samples_are_night(self):
        assert _time_of_day_from_brightness([10.0, 15.0, 8.0]) == "night"

    def test_mid_samples_are_dusk_dawn(self):
        assert _time_of_day_from_brightness([70.0, 65.0, 80.0]) == "dusk_dawn"

    def test_no_samples_is_unknown_not_a_guess(self):
        assert _time_of_day_from_brightness([]) == "unknown"

    def test_uses_the_average_not_a_single_outlier_frame(self):
        # One very dark frame (e.g. a brief lens flare/blackout) among mostly
        # bright ones should not flip the whole segment to "night".
        samples = [200.0] * 20 + [2.0]
        assert _time_of_day_from_brightness(samples) == "day"


# ---------------------------------------------------------------------------
# Camera-motion compensation (the "TikTok clip tagged intersection" bug):
# subtracting each frame's own median object-displacement removes shared
# camera pan/shake before it reaches the scene-type direction-diversity
# heuristic.
# ---------------------------------------------------------------------------

class TestCompensateCameraMotion:
    def test_uniform_pan_is_cancelled_out(self):
        # Three objects all "moving" the same way purely because the camera
        # panned right - after compensation they should be ~stationary
        # relative to each other.
        panned = [(10.0, 0.0), (10.0, 0.0), (11.0, 0.0)]
        result = _compensate_camera_motion(panned)
        for dx, dy in result:
            assert abs(dx) <= 1.0
            assert dy == 0.0

    def test_one_real_mover_stands_out_after_compensation(self):
        # Two objects pan with the camera, one genuinely walks against it.
        vecs = [(10.0, 0.0), (10.0, 0.0), (-15.0, 0.0)]
        result = _compensate_camera_motion(vecs)
        # The two panning objects collapse near zero; the real mover's
        # residual stays large and in the opposite direction.
        stationary = [v for v in result if abs(v[0]) < 1.0]
        mover = [v for v in result if abs(v[0]) >= 1.0]
        assert len(stationary) == 2
        assert len(mover) == 1
        assert mover[0][0] < 0

    def test_fewer_than_two_vectors_passed_through_unchanged(self):
        assert _compensate_camera_motion([]) == []
        assert _compensate_camera_motion([(5.0, 3.0)]) == [(5.0, 3.0)]
