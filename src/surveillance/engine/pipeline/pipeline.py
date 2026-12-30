"""
pipeline.py

End-to-end orchestration: read camera feed, run background subtraction,
encode with ROI-aware compression, index metadata.

Designed to run continuously on low-spec hardware (Raspberry Pi, old x86 box).
No GPU required.

Author: Bloodawn (KheivenD)
Enhancement module integration: Victor Teixeira

Usage:
    python pipeline.py --input /dev/video0 --camera-id cam_01 --output outputs/
    python pipeline.py --input footage/test_clip.mp4 --camera-id cam_test
    python pipeline.py --input footage/test_clip.mp4 --camera-id cam_test --warmup 150
    python pipeline.py --input footage/test_clip.mp4 --camera-id cam_test --enhance
    python pipeline.py --input footage/test_clip.mp4 --camera-id cam_test --enhance --enhance-scale 2
"""

import argparse
import logging
import re
import os
from types import SimpleNamespace
from datetime import datetime
from pathlib import Path

import cv2

from surveillance.storage.db import initialize_database
from surveillance.media.frame_source import FrameSource
from surveillance.telemetry.redact import scrub_url_credentials
from surveillance.engine.search import still_scene
from surveillance.engine.motion.background_subtraction import (
    BackgroundSubtractor, ForegroundRegion,
)
from surveillance.engine.detection.object_hold import ObjectHolder, covered
from surveillance.engine.detection.still_boxes import StillCheck
from surveillance.engine.compression.roi_encoder import ROIEncoder, _MODE_LABELS
from surveillance.engine.enhancement.enhancer import Enhancer
from surveillance.demo.demo_metadata import DemoMetadataWriter
from surveillance.engine.pipeline.modes import get_mode_decision, validate_mode
from surveillance.engine.pipeline.motion_compensation import (  # noqa: F401 (re-exported)
    _MAX_CENTROID_JUMP_PX,
    _match_motion_vectors,
    _compensate_camera_motion,
)
from surveillance.engine.pipeline.run_settings import (  # noqa: F401 (re-exported)
    _AV1_CRF_OFFSET,
    _AV1_CRF_CODECS,
    _is_stream_source,
    _time_of_day_from_mean,
    _time_of_day_from_brightness,
    _mean_brightness,
    _source_bitrate_kbps,
    _apply_vmaf_target,
    _resolve_max_bitrate_kbps,
    _resolve_foreground_crf,
    _resolve_codec,
    _resolve_background_crf,
    _resolve_denoise,
    NIGHT_LUMA_THRESHOLD,
)
from surveillance.engine.pipeline.segment_stats import (
    _SegmentStats,
)
from surveillance.engine.pipeline.mode2_background import (
    _segment_background,
    _refreshed_background,
    _RoiSharpener,
    _Mode2Plate,
)
from surveillance.engine.pipeline.components import (  # noqa: F401 (re-exported)
    _yolo_model_available,
    _min_motion_area,
    _build_object_filter,
    _build_enhancer,
)
from surveillance.engine.pipeline.zone_events import (  # noqa: F401 (re-exported)
    _load_zone_event_setup,
    _event_label,
    _step_events,
)


def _stop_requested(stop_event) -> bool:
    return (
        stop_event is not None
        and hasattr(stop_event, "is_set")
        and stop_event.is_set()
    )


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)s  %(message)s",
)
log = logging.getLogger(__name__)


def _sanitize_camera_id(camera_id: str) -> str:
    """
    Strip any characters from camera_id that are unsafe in file paths.

    Allows only alphanumeric characters, underscores, and hyphens.
    A camera_id like '../../etc/passwd' becomes '______etc_passwd'.
    This prevents path traversal when camera_id is embedded in output filenames.
    """
    return re.sub(r"[^a-zA-Z0-9_-]", "_", camera_id)


# Regions kept without being a finding, and the margin motion boxes carry
# (get_foreground_regions' default pad).
_WHOLE_FRAME_LABELS = ("warmup", "camera moving")
_MOTION_PAD = 20


def _frames_to_seconds(frame_count: int, fps) -> float:
    """``frame_count`` frames as seconds, or 0.0 when fps is unknown."""
    return (frame_count / fps) if fps and fps > 0 else 0.0


def _classify_regions(obj_filter, frame, raw_regions, stats, t_seconds):
    """Run the YOLO gate; return (kept regions, {id(region): label text}).

    The gate drops leaves, shadows and false detections. Tiny boxes are
    passed through unfiltered by ObjectFilter so real targets that are
    briefly small are not silently dropped. When ``stats`` is given (a
    segment is open) the labels also feed that segment's metadata.
    """
    if obj_filter is None:
        return raw_regions, {}
    regions = obj_filter.filter(frame, raw_regions)
    detected = getattr(obj_filter, "last_detected_classes", {})
    labels = {}
    for i, r in enumerate(regions):
        names = detected.get(i) or ()
        if names:
            labels[id(r)] = ", ".join(sorted(names))
    if stats is not None and hasattr(obj_filter, "last_detected_classes"):
        for names in obj_filter.last_detected_classes.values():
            stats.note_classes(names, t_seconds)
        stats.note_counts(obj_filter.last_detected_classes.values())
        # Pose-verified subset of person detections (planner 6.11).
        if hasattr(obj_filter, "pose_confirmed_count"):
            stats.note_pose(obj_filter.pose_confirmed_count())
    return regions, labels


def _overlay_time_text(overlays, is_live, frame_index, fps):
    """Clock text for the frame overlay: wall clock when live, else clip time."""
    if not overlays:
        return None
    if is_live:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    secs = int(frame_index / fps) if fps > 0 else 0
    return f"{secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}"


def _log_progress(frame_index, total_frames, segment_index) -> None:
    if total_frames > 0:
        log.info("Progress: frame %d/%d (%.0f%%), segment %d",
                 frame_index, total_frames, 100.0 * frame_index / total_frames,
                 segment_index + 1)
    else:
        log.info("Progress: %d frames processed, segment %d",
                 frame_index, segment_index + 1)


def _log_encryption_notice(password, key_file) -> None:
    log.info("Encryption enabled (AES-256-GCM, %s mode).",
             "key file" if key_file else "password")


def _log_mode2_guards(clean_seconds, clean_frames, post_warmup_frames,
                      lag_seconds, lag_frames) -> None:
    log.info("Mode2 clean background guard: %.1fs (%d consecutive frames)",
             clean_seconds, clean_frames)
    log.info("Mode2 post-warmup background quarantine: 1.0s (%d frames)",
             post_warmup_frames)
    log.info("Mode2 clean background capture lag: %.1fs (%d frames)",
             lag_seconds, lag_frames)


def _quietly(what: str, fn) -> None:
    """Run one cleanup step; log and swallow a failure so the next step still runs."""
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        log.warning("Cleanup step failed (%s): %s", what, exc)


class _PipelineRun:
    """One pipeline run: setup, the frame loop, segment handling and teardown.

    ``o`` carries the run_pipeline arguments by name. The state that used to be
    closure variables inside run_pipeline lives on the instance.
    """

    def __init__(self, o):
        self.o = o
        validate_mode(o.mode)
        if o.encrypt and not o.encrypt_password and not o.encrypt_key_file:
            # Fail closed: silently writing plaintext after asking for
            # encryption is worse than refusing to start.
            raise ValueError("encrypt=True requires encrypt_password or encrypt_key_file")
        self.mode = o.mode
        self.input_source = o.input_source
        self.output_dir = o.output_dir
        self.stop_event = o.stop_event
        try:
            self._open_source()
            self._setup_events()
            self.subtractor = BackgroundSubtractor(
                method=o.bg_method,
                min_area=_min_motion_area(self.mode, self.frame_w, self.frame_h))
            self._build_encoder()
            self._setup_enhancement()
            self._init_state()
        except BaseException:
            # run() never starts, so its teardown would never release these.
            self._abandon_setup()
            raise

    def _abandon_setup(self) -> None:
        for name, close in (("src", "release"), ("enh", "shutdown"), ("demo_writer", "close")):
            res = getattr(self, name, None)
            if res is not None:
                _quietly(f"close {name}", getattr(res, close))


    def _open_source(self) -> None:
        o = self.o
        # Sanitize camera_id to prevent path traversal in output filenames.
        safe_camera_id = _sanitize_camera_id(o.camera_id)
        if safe_camera_id != o.camera_id:
            log.warning(f"camera_id sanitized: {o.camera_id!r} -> {safe_camera_id!r}")
        self.camera_id = safe_camera_id

        Path(o.output_dir).mkdir(parents=True, exist_ok=True)

        # Use FrameSource to support both video files and CDnet image sequences.
        self.src = FrameSource(str(o.input_source) if not isinstance(o.input_source, int)
                               else o.input_source)

        # If the source provides a temporal_roi (CDnet benchmark), use that as the
        # warmup count so results are comparable to published CDnet scores.
        # A fixed 120 frames eats a third of a short clip, so scale the default
        # down to at most a tenth of the file (never below 15 frames). Long clips
        # keep the full warm-up.
        warmup_frames = o.warmup_frames
        _clip_frames = int(getattr(self.src, "total_frames", 0) or 0)
        if _clip_frames > 0 and warmup_frames > 0:
            warmup_frames = min(warmup_frames, max(15, _clip_frames // 10))
        self.effective_warmup = self.src.get_warmup_frames(fallback=warmup_frames)

        self.fps = self.src.fps
        self.frame_w = self.src.width
        self.frame_h = self.src.height
        # 0 for live streams. Used for percent-done logging and the bitrate cap.
        self.total_frames = int(getattr(self.src, "total_frames", 0) or 0)
        self.frames_per_segment = max(1, int(self.fps * o.segment_seconds))
        self.mode2_clean_frames = max(1, int(round(self.fps * o.mode2_clean_seconds)))
        self.mode2_background_lag_frames = max(
            0, int(round(self.fps * o.mode2_background_lag_seconds)))
        self.mode2_post_warmup_guard_frames = max(1, int(round(self.fps * 1.0)))

        # The encoder writes to the same file, so segments and metadata share one DB.
        self.db_path = str(Path(o.output_dir) / "metadata.db")

        log.info(f"Source: {scrub_url_credentials(o.input_source)} | "
                 f"{self.frame_w}x{self.frame_h} @ {self.fps:.1f}fps")

    def _setup_events(self) -> None:
        o = self.o
        # R5 TASKS 5.6/5.7: zone masks + behavior events.
        (self._zone_cfg, self._event_engine, self._zone_filter,
         self._append_events) = _load_zone_event_setup(self.camera_id)

        # Week 3 TASK 3.7: throttled "last seen" still for the zone editor's
        # background image. Best effort like the event engine above; a camera
        # id that fails validation just means no cached still, never a crash.
        from surveillance.media.camera_frame_cache import ThrottledFrameWriter as _FrameCacheWriter
        self._frame_cache = _FrameCacheWriter(self.camera_id)
        log.info(f"Segment length: {o.segment_seconds}s ({self.frames_per_segment} frames)")
        log.info(f"Mode: {self.mode}")
        warmup_secs = _frames_to_seconds(self.effective_warmup, self.fps)
        log.info(f"Warmup: {self.effective_warmup} frames (~{warmup_secs:.1f}s)")
        if self.total_frames > 0:
            log.info("Source length: %d frames (~%.1fs)", self.total_frames,
                     (self.total_frames / self.fps) if self.fps > 0 else 0.0)
        if o.verbose:
            log.info("Verbose logging ON: per-frame progress and per-segment detail.")
        if self.mode == "mode2":
            _log_mode2_guards(o.mode2_clean_seconds, self.mode2_clean_frames,
                              self.mode2_post_warmup_guard_frames,
                              o.mode2_background_lag_seconds, self.mode2_background_lag_frames)

    def _build_encoder(self) -> None:
        o = self.o
        mode = self.mode
        # Mode 2/3 do extra per-frame compositing work; ultrafast encoding keeps
        # overall CPU load manageable. Mode 0/1 can afford slightly better compression.
        encode_preset = "ultrafast" if mode in ("mode2", "mode3") else "veryfast"

        # Per-mode foreground CRF, documented on _resolve_foreground_crf.
        # Author: Bloodawn (KheivenD), 2026-05-31 (M0 TASK 0.3).
        resolved_crf = _resolve_foreground_crf(mode, o.crf)

        # Codec resolution (TASK 1.6, codec gate RESOLVED 2026-06-01). When the
        # caller passes no explicit codec (codec is None / "auto"), pick the
        # per-mode default: mode0/mode1 -> H.264 (libx264), mode2/mode3 -> AV1
        # (libsvtav1). An explicit codec always wins. ROIEncoder still auto-falls
        # back to FALLBACK_CODEC if the running FFmpeg lacks the chosen encoder.
        # Author: Bloodawn (KheivenD), 2026-06-02 (per-mode codec).
        codec = _resolve_codec(mode, o.codec)

        # VMAF-targeted rate control (R5 TASK 5.1). Opt-in: when target_vmaf is
        # set and the source is a FILE, sample-encode a few short segments to
        # find the largest CRF (smallest file) that still clears the perceptual
        # target. The search never raises and never hangs: any failure (no
        # libvmaf, live source, no convergence) keeps resolved_crf and logs the
        # reason. Design: docs/RESEARCH-VMAF-TARGET.md.
        resolved_crf = _apply_vmaf_target(o.input_source, codec, resolved_crf,
                                          o.target_vmaf, encode_preset)

        # Background CRF (dual-CRF background stream). None keeps the encoder's own
        # default; a preset (M3 TASK 3.1) or explicit caller can raise it for more
        # background compression. Author: Bloodawn (KheivenD), 2026-06-03.
        bg_crf = _resolve_background_crf(o.background_crf)

        # Auto safety cap: on hard or noisy footage, or with the ultrafast preset
        # of modes 2 and 3, CRF encoding can land above the source's own bitrate
        # and produce a "compressed" file bigger than the original. Without an
        # explicit --max-bitrate-kbps, cap at the source file's average bitrate.
        # Skipped for mode0 (its Archive preset is "quality over size"), for live
        # sources (no file to measure), and when the caller gave a cap (theirs
        # wins, even above the source rate).
        max_bitrate_kbps = _resolve_max_bitrate_kbps(
            mode, o.max_bitrate_kbps, o.input_source, self.total_frames, self.fps)

        denoise = _resolve_denoise(o.denoise, mode, o.input_source)

        self.encoder = ROIEncoder(
            output_dir=o.output_dir,
            db_path=self.db_path,
            preset=encode_preset,
            codec=codec,
            foreground_crf=resolved_crf,
            background_crf=bg_crf,
            # R4 Phase 2 (docs/RESEARCH-COMPRESSION.md): long-GOP default on,
            # optional capped-CRF / denoise / encoder-level ROI. The GUI and CLI
            # pass these through; defaults leave behaviour unchanged except the
            # (safe, seekable) 20s keyframe interval.
            max_bitrate_kbps=int(max_bitrate_kbps or 0),
            denoise=denoise or "",
            roi_qp=bool(o.roi_qp),
            gop_seconds=int(o.gop_seconds if o.gop_seconds is not None else 20),
        )
        encoder = self.encoder
        encoder.mode = mode
        encoder.codec_requested = str(o.codec or "auto").strip().lower() or "auto"
        # getattr fallbacks keep this diagnostic line working against lightweight
        # encoder doubles in the tests; the real ROIEncoder always has these.
        log.info("Encoder: codec=%s (resolved %s), fg_crf=%d, bg_crf=%d, gop=%ss, "
                 "cap=%skbps, denoise=%s, roi_qp=%s (mode=%s)",
                 codec, getattr(encoder, "codec", codec), resolved_crf, bg_crf,
                 getattr(encoder, "gop_seconds", "?"),
                 getattr(encoder, "max_bitrate_kbps", 0) or "off",
                 getattr(encoder, "denoise", "") or "off",
                 getattr(encoder, "roi_qp", False), mode)
        initialize_database(self.db_path)
        # One overlay switch for every entry point: burn boxes with class names,
        # the mode name and the time into the picture, or (the default) keep the
        # picture clean and save the boxes beside the clip.
        try:
            encoder.draw_roi_boxes = bool(o.overlays)
        except AttributeError:  # pragma: no cover - minimal test doubles
            pass

    def _setup_enhancement(self) -> None:
        o = self.o
        self.obj_filter = _build_object_filter(
            o.object_filter, o.filter_confidence, o.use_pose_classification,
            o.pose_confidence,
            context_pad=1.0 if self.mode in ("mode2", "mode3") else 0.0)

        self.enhancer: Enhancer | None = None
        self.enh = None
        if o.enhance or o.upscale_output:
            self.enhancer = _build_enhancer(
                o.enhance_scale, o.enhance_device, o.enhance_model, o.enhance_every_n,
                o.enhance_max_roi_px, o.upscale_output)
            if o.enhance:
                self.enh = _RoiSharpener(self.enhancer, o.enhance_every_n,
                                          o.enhance_max_roi_px)

        if o.encrypt:
            _log_encryption_notice(o.encrypt_password, o.encrypt_key_file)

        self.demo_writer: DemoMetadataWriter | None = None
        if o.demo:
            demo_jsonl = Path(o.output_dir) / f"{self.camera_id}_{self.mode}_demo_frames.jsonl"
            self.demo_writer = DemoMetadataWriter(demo_jsonl)
            log.info(f"Demo metadata enabled: {demo_jsonl}")

    def _init_state(self) -> None:
        # FFmpeg is opened at segment start and frames are piped one by one as
        # they are read, so encoding and decoding overlap and nothing is buffered.
        self.plate = _Mode2Plate(self.fps, self.mode2_clean_frames,
                                 self.mode2_background_lag_frames,
                                 self.mode2_post_warmup_guard_frames)
        self.post_warmup_frame_count = 0
        self.source_frame_index = -1
        self.frames_in_segment = 0          # frames written to current open pipe
        self.target_frames_this_segment = 0
        self.segment_index = 0
        self.segment_open = False           # whether an FFmpeg pipe is open
        self.current_bg_frame = None        # background used for the current mode2 segment
        self.mode_label = _MODE_LABELS.get(self.mode, "") if self.o.overlays else ""
        self._is_live_source = not (isinstance(self.input_source, (str, os.PathLike))
                                    and os.path.isfile(self.input_source))
        self.object_only = (self.mode == "mode3")
        self.holder = None
        self.held_boxes: list = []
        if self.mode in ("mode2", "mode3") and self.obj_filter is not None \
                and self.obj_filter.active:
            self.holder = ObjectHolder(self.obj_filter.locate, self.fps)
        self.camera_was_moving = False
        self.camera_was_shaky = False
        self.still_check = StillCheck(self.fps)
        self.stats = _SegmentStats()
        self.still = still_scene.StillScene()


    def _open_new_segment(self, first_frame, first_regions, start_frame_index: int = 0):
        """Open FFmpeg pipe for a new segment.  Returns the background frame used."""
        o = self.o
        mode = self.mode
        self.stats.reset()
        self.still = still_scene.StillScene()

        # The CRF is fixed for the whole segment when it opens. Modes 0 and 2 keep
        # every frame, so their segments open on whatever frame comes next, often
        # an empty one; without this a quiet start would apply the heavier
        # background CRF to the objects that appear later in the same segment.
        # Modes 1 and 3 only open a segment on a frame that has detections.
        has_targets = mode in ("mode0", "mode2") or len(first_regions) > 0

        # Use real YOLO labels if available, otherwise fall back to unknown
        obj_filter = self.obj_filter
        if obj_filter is not None and hasattr(obj_filter, "last_detected_classes"):
            obj_type = obj_filter.classify_detected_objects()
            for labels in obj_filter.last_detected_classes.values():
                self.stats.note_classes(labels, 0.0)
        else:
            obj_type = "unknown"

        bg = None
        if mode == "mode2":
            # The written frames may be upscaled; the background must match
            # them whichever source it came from.
            bg = _segment_background(
                self.plate.last_clean, self.plate.median.image(), first_frame,
                self.enhancer if o.upscale_output else None)
        # Pass source path so the encoder can mux audio back in after encoding.
        # Only file sources have audio, and only modes that keep every frame
        # can line it up: mode1 and mode3 drop frames, so their audio would
        # drift. The audio starts where this segment's first frame sits in
        # the source.
        src_path = (str(self.input_source)
                    if isinstance(self.input_source, (str, os.PathLike)) else None)
        self.encoder.begin_segment(
            frame_shape=first_frame.shape,
            fps=self.fps,
            camera_id=self.camera_id,
            has_targets=has_targets,
            object_type=obj_type,
            source_path=src_path,
            mux_audio=mode in ("mode0", "mode2"),
            audio_start_s=_frames_to_seconds(start_frame_index, self.fps),
            encrypt=o.encrypt,
            encrypt_password=o.encrypt_password,
            encrypt_key_file=o.encrypt_key_file,
        )
        return bg

    def _close_segment(self, discard: bool = False) -> None:
        """Close the current open pipe and save the segment.

        Args:
            discard: If True, kill FFmpeg immediately without waiting for the
                     output file to flush. Used when a stop is requested so the
                     thread can exit without waiting up to 30s for a full segment.
        """
        encoder = self.encoder
        if discard:
            encoder.abort_segment()
            log.info("Segment %d aborted by stop request.", self.segment_index + 1)
            self._segment_done()
            return

        # Use the source's frame_w/frame_h, not the last-read frame: that frame
        # is None when the segment closes because the source hit EOF.
        picture = self.still.picture()
        self._note_still_objects(picture)
        meta = self.stats.summary(self.target_frames_this_segment, self.frame_w, self.frame_h)
        out = encoder.finish_segment(**meta)
        # Modes 0 and 2 keep the whole scene in the video. Never for a locked
        # clip: the picture would be readable without the password.
        if picture is not None and self.mode in ("mode1", "mode3") and not self.o.encrypt:
            still_scene.save(out["file_path"], picture)
        log.info("Saved segment %d: %s [type=%s color=%s scene=%s %s]",
                 self.segment_index + 1, out["file_path"],
                 getattr(encoder, "_stream_object_type", "?"),
                 meta["dominant_color"] or "?", meta["scene_type"], meta["time_of_day"])
        if out.get("sharpness_label"):
            log.info("Target ROI sharpness: %s (score=%.1f)",
                     out["sharpness_label"], out["avg_sharpness"])
        self._log_segment_detail(out, meta)
        self._segment_done()

    def _note_still_objects(self, picture) -> None:
        """List what never moved too. The per-frame detector only looks where
        something moved, so a parked truck would be missing from search."""
        if picture is None or not hasattr(self.obj_filter, "classes_in_picture"):
            return
        classes = self.obj_filter.classes_in_picture(picture)
        # Time 0: a still thing is there from the first frame of the clip.
        self.stats.note_classes(classes, 0.0)

    def _log_segment_detail(self, out, meta) -> None:
        # Logged at Normal verbosity too: detections, size, ratio vs raw, progress.
        try:
            seg_bytes = Path(out["file_path"]).stat().st_size
        except OSError:
            seg_bytes = 0
        raw_bytes = (max(1, self.frames_in_segment) * max(1, self.frame_w)
                     * max(1, self.frame_h) * 3)
        ratio = (raw_bytes / seg_bytes) if seg_bytes else 0.0
        pct = ((" | %.0f%% of source" % (100.0 * self.source_frame_index / self.total_frames))
               if self.total_frames > 0 else "")
        log.info("  segment %d detail: %d people, %d vehicles | %d frames | "
                 "%.1f KB (~%.1fx vs raw)%s",
                 self.segment_index + 1, meta["person_count"], meta["vehicle_count"],
                 self.frames_in_segment, seg_bytes / 1024.0, ratio, pct)

    def _segment_done(self) -> None:
        self.frames_in_segment = 0
        self.target_frames_this_segment = 0
        self.segment_index += 1


    def run(self) -> None:
        log.info("Pipeline running (streaming encoder, no frame buffer). Press Ctrl+C to stop.")
        try:
            while self._next_frame():
                pass
        except KeyboardInterrupt:
            # Re-raised after teardown so a caller (watchfolder) cannot mistake
            # a half-encoded file for a finished one.
            log.info("Interrupted by user.")
            raise
        finally:
            self._teardown()

    def _next_frame(self) -> bool:
        """Read and handle one frame. False ends the run."""
        if _stop_requested(self.stop_event):
            log.info("Stop event received. Ending pipeline loop.")
            return False

        ret, frame = self.src.read()
        if not ret:
            log.info("End of source. Closing final segment.")
            return False

        self.source_frame_index += 1
        try:
            self._frame_cache.maybe_save(frame)
        except Exception as _cexc:  # noqa: BLE001 - a thumbnail must never stall a run
            log.debug("Frame cache write skipped: %s", _cexc)
        return self._handle_frame(frame)

    def _detect(self, frame):
        """Background-subtract, classify and zone-filter one frame; run behaviour events.

        Returns (regions, region_labels)."""
        mode = self.mode
        mask = self.subtractor.apply(frame)
        steadied = getattr(self.subtractor, "aligned_frame", None)
        self.still_check.observe(frame if steadied is None else steadied)
        if getattr(self.subtractor, "camera_moving", False) is True:
            return self._whole_frame(frame)
        self._note_camera_state(mode)
        if mode == "mode2" and self.source_frame_index % 2 == 0:
            # Lined up with the model, so a wobbling camera does not blur the plate.
            aligned = getattr(self.subtractor, "aligned_frame", None)
            self.plate.learn(frame if aligned is None else aligned, self.held_boxes)
        raw_regions = self.subtractor.get_foreground_regions(mask)

        # R5 TASK 5.6: exclude-zone mask. A region dropped here never
        # becomes foreground at all - no event, no ROI bits - which is
        # the double win the spec names (fewer false alerts AND smaller
        # files, e.g. mask the road and the tree line, watch the door).
        # It runs before classification so a masked car never reaches the
        # segment's class metadata either.
        if self._zone_cfg and self._zone_cfg["exclude"]:
            raw_regions = self._zone_filter(raw_regions, self._zone_cfg["exclude"],
                                            self.frame_w, self.frame_h)

        # Warmup blobs are noise, so they stay out of the clip's metadata
        # (mode 0 has always noted them).
        counted = self.segment_open and (
            mode == "mode0" or self.source_frame_index >= self.effective_warmup)
        regions, region_labels = _classify_regions(
            self.obj_filter, frame, raw_regions,
            self.stats if counted else None,
            self.frames_in_segment / max(self.fps, 1.0))

        # R5 TASK 5.7: behavior events on tracked objects (line-crossing,
        # loitering, direction), recorded to <output_dir>/events.jsonl. Not during
        # warmup: the subtractor is still adapting and its blobs are noise.
        if (self._event_engine is not None
                and self.source_frame_index >= self.effective_warmup
                and not _step_events(
                    self._event_engine, self._append_events, regions, self.frame_w,
                    self.frame_h, self.source_frame_index / max(self.fps, 1.0),
                    self.output_dir, self.camera_id, region_labels)):
            self._event_engine = None
        return regions, region_labels

    def _whole_frame(self, frame):
        """The view is new (panned, tilted or knocked): keep all of it.

        Motion cannot be told apart from the camera's own movement here, so
        neither the detector filter, the zones nor the events get a say.
        """
        if not self.camera_was_moving:
            self.camera_was_moving = True
            self.plate.forget()
            # Held boxes belong to the old view.
            self.held_boxes = []
            if self.holder is not None:
                self.holder.reset()
            self.still_check.reset()
            log.info("Camera moved at %.1fs: keeping whole frames until it settles.",
                     _frames_to_seconds(self.source_frame_index, self.fps))
        height, width = frame.shape[:2]
        region = ForegroundRegion(0, 0, width, height, width * height)
        return [region], {id(region): "camera moving"}

    def _note_camera_state(self, mode: str) -> None:
        """Log camera shake once, and replace the mode 2 plate after a move."""
        shake = getattr(self.subtractor, "_shake", None)
        if not self.camera_was_shaky and getattr(shake, "shaky", False) is True:
            self.camera_was_shaky = True
            log.info("Camera shake at %.1fs: lining frames up for motion detection.",
                     _frames_to_seconds(self.source_frame_index, self.fps))
        if not self.camera_was_moving:
            return
        self.camera_was_moving = False
        fresh = self.subtractor.background_image() if mode == "mode2" else None
        if fresh is None:
            return
        self.plate.restart(fresh)
        if self.segment_open and self.current_bg_frame is not None:
            self.current_bg_frame = _refreshed_background(
                fresh, self.current_bg_frame, self.enhancer, self.o.upscale_output)

    def _write_opening_frame(self, frame) -> bool:
        """Keep a warmup frame: the model cannot say yet what moves in it.

        Mode 0 writes it without boxes. The other modes keep the whole picture,
        so nothing that happens in the first seconds is lost.
        """
        if self.source_frame_index + 1 == self.effective_warmup:
            log.info("Warmup complete after %d frames. Motion detection in use.",
                     self.effective_warmup)
        regions, labels = [], {}
        if self.mode != "mode0":
            height, width = frame.shape[:2]
            region = ForegroundRegion(0, 0, width, height, width * height)
            regions, labels = [region], {id(region): "warmup"}
        was_open = self.segment_open
        if was_open:
            self.stats.observe_frame(frame, [])
        keep_going = self._write_frame(frame, regions, labels)
        if self.segment_open and not was_open:
            self.stats.observe_frame(frame, [])
        return keep_going

    def _rebuild_opening_plate(self, frame) -> None:
        """Mode 2: swap the first-frame plate for the one learned during warmup."""
        enhancer = self.enhancer if self.o.upscale_output else None
        first = enhancer.upscale_frame(frame) if enhancer is not None else frame
        self.current_bg_frame = _segment_background(
            self.plate.last_clean, self.plate.median.image(), first, enhancer)

    def _handle_frame(self, frame) -> bool:
        o = self.o
        mode = self.mode
        regions, region_labels = self._detect(frame)

        if self.source_frame_index < self.effective_warmup:
            return self._write_opening_frame(frame)
        if (mode == "mode2" and self.segment_open
                and self.source_frame_index == self.effective_warmup):
            self._rebuild_opening_plate(frame)

        # Per-frame metadata accumulation
        if self.segment_open:
            self.stats.observe_frame(frame, regions)

        self.post_warmup_frame_count += 1

        # Verbose: progress every 100 frames to the SSE log and console.
        self._report_progress()

        # Optional: sharpen foreground ROIs before encoding.
        if self.enh is not None and regions:
            frame = self.enh.step(frame, regions)

        mode_decision = get_mode_decision(mode, regions)
        # Modes 2 and 3 show only the boxes, so an object that stopped (or
        # that motion missed for a moment) needs a box of its own. It does not
        # count as activity for mode 3: which frames are kept is unchanged.
        held = self._held_regions(frame, regions, region_labels)

        # Track clean-background streak for mode2 keyframe refresh.
        #
        # A frame is only eligible if it has no target. That means the
        # clean background comes from actual empty gaps between events,
        # including frames where optional YOLO filtering rejected every
        # detection. Never learn a clean keyframe during warmup or during
        # the first second after warmup; that window is where the detector
        # is most likely to briefly miss an object already on screen.
        #
        # The actual keyframe is chosen when the skip ends, not while the
        # skip is still happening. This lets us pick a frame from before
        # the detected object re-entered the scene, instead of the final
        # skipped frame that may still contain a missed object.
        if mode == "mode2":
            self.current_bg_frame = self.plate.track(
                frame, mode_decision.target_detected or bool(held),
                self.post_warmup_frame_count,
                self.segment_open, self.current_bg_frame, self.enhancer, o.upscale_output)

        if mode_decision.target_detected:
            self.target_frames_this_segment += 1

        if o.show_preview and self._preview_quit(frame, regions):
            return False

        if not mode_decision.buffer_frame:
            # Modes 1 and 3: a frame with no activity is not part of any segment
            return True
        return self._write_and_count_opening(frame, regions, region_labels, held)

    def _report_progress(self) -> None:
        if self.o.verbose and self.post_warmup_frame_count % 100 == 0:
            _log_progress(self.source_frame_index, self.total_frames, self.segment_index)

    def _preview_quit(self, frame, regions) -> bool:
        """Show the preview window; True when the user pressed q."""
        cv2.imshow("Pipeline Preview", self.subtractor.draw_regions(frame, regions))
        return cv2.waitKey(1) & 0xFF == ord("q")

    def _held_regions(self, frame, regions, region_labels) -> list:
        """Boxes for objects that are still there; adds their labels."""
        if self.holder is None or self.camera_was_moving:
            return []
        held = []
        for x, y, w, h, label in self.holder.step(
                frame, [r.to_tuple() for r in regions]):
            region = ForegroundRegion(x, y, w, h, w * h)
            region_labels[id(region)] = label
            held.append(region)
        self.held_boxes = [r.to_tuple() for r in held]
        return held

    def _unlisted_boxes(self, boxes, labels, motion_count: int) -> set:
        """Positions in ``boxes`` that stay in the picture but are not shown.

        The first ``motion_count`` are motion boxes: hidden when they are a
        whole-frame box or nothing in them went anywhere. The rest are held
        objects: shown only if they have travelled and no shown motion box
        already covers them, so one car does not get two boxes.
        """
        unlisted = {i for i in range(motion_count)
                    if labels[i] in _WHOLE_FRAME_LABELS
                    or self.still_check.is_still(boxes[i], pad=_MOTION_PAD)}
        listed = [boxes[i] for i in range(motion_count) if i not in unlisted]
        for i in range(motion_count, len(boxes)):
            if boxes[i] not in self.holder.travelled_boxes or covered(boxes[i], listed):
                unlisted.add(i)
        return unlisted

    def _write_and_count_opening(self, frame, regions, region_labels, held=()) -> bool:
        was_open = self.segment_open
        keep_going = self._write_frame(frame, regions, region_labels, held)
        if self.segment_open and not was_open:
            # The opening frame was classified before a segment existed to
            # collect its stats, so count it now.
            self.stats.observe_frame(frame, regions)
            if self.obj_filter is not None and hasattr(self.obj_filter, "last_detected_classes"):
                self.stats.note_counts(self.obj_filter.last_detected_classes.values())
            if self.obj_filter is not None and hasattr(self.obj_filter, "pose_confirmed_count"):
                self.stats.note_pose(self.obj_filter.pose_confirmed_count())
        return keep_going

    def _write_frame(self, frame, regions, region_labels, held=()) -> bool:
        """Encode one kept frame, opening and closing segments as needed."""
        o = self.o
        # Full-frame output upscale - increases the output video resolution.
        # Runs synchronously (bicubic is ~microseconds; Real-ESRGAN if installed).
        # Bounding box coordinates are scaled to match the upscaled frame.
        if self.enhancer is not None and o.upscale_output:
            frame = self.enhancer.upscale_frame(frame)

        # Open a new FFmpeg pipe when we start a fresh segment
        if not self.segment_open:
            self.current_bg_frame = self._open_new_segment(
                frame, regions, self.source_frame_index)
            self.segment_open = True

        # Check stop before writing (avoids writing a frame when we're about to abort)
        if _stop_requested(self.stop_event):
            log.info("Stop event received mid-segment. Ending pipeline loop.")
            return False

        self.still.add(frame)
        shown = [*regions, *held]
        boxes = [r.to_tuple() for r in shown]
        box_labels = [region_labels.get(id(r), "") for r in shown]
        unlisted = self._unlisted_boxes(boxes, box_labels, len(regions))
        time_text = _overlay_time_text(o.overlays, self._is_live_source,
                                       self.source_frame_index, self.fps)
        if o.upscale_output and o.enhance_scale > 1 and boxes:
            s = o.enhance_scale
            boxes = [(x * s, y * s, w * s, h * s) for x, y, w, h in boxes]
        self.encoder.write_frame(
            frame=frame,
            boxes=boxes,
            background_frame=self.current_bg_frame,
            object_only=self.object_only,
            mode_label=self.mode_label,
            measure_sharpness=(len(boxes) > 0),
            labels=box_labels,
            time_text=time_text,
            # No 8x background blur: mode 0 must leave the picture visually
            # unchanged (product direction 2026-10-01), and modes 2 and 3
            # already trade background detail for size by compositing.
            compress_background=False,
            **({"unlisted": unlisted} if unlisted else {}),
        )
        self.frames_in_segment += 1

        if self.demo_writer is not None:
            self.demo_writer.write_record(
                source_frame_index=self.source_frame_index,
                source_time_seconds=(self.source_frame_index / self.fps) if self.fps > 0 else 0.0,
                mode=self.mode,
                segment_index=self.segment_index,
                frame_index_within_segment=self.frames_in_segment - 1,
                regions=regions,
            )

        # Close and save when segment is full
        if self.frames_in_segment >= self.frames_per_segment:
            log.info("Segment %d full (%d frames, %d target frames)",
                     self.segment_index + 1, self.frames_in_segment,
                     self.target_frames_this_segment)
            self._close_segment()
            self.segment_open = False
            self.current_bg_frame = None
        return True


    def _teardown(self) -> None:
        try:
            self._close_final_segment()
        finally:
            self._release_resources()

    def _close_final_segment(self) -> None:
        stopping = _stop_requested(self.stop_event)
        # Close any open pipe for the final partial segment
        if self.segment_open and self.frames_in_segment > 0:
            if stopping and not self._is_live_source:
                # User hit STOP on a file. Kill FFmpeg immediately, no flush wait.
                log.info("Stop requested: aborting open segment (%d frames).",
                         self.frames_in_segment)
                self._close_segment(discard=True)
            else:
                log.info("Flushing final partial segment (%d frames).", self.frames_in_segment)
                try:
                    self._close_segment()
                except Exception as _fexc:  # noqa: BLE001 - a bad last clip must not hide why the run ended
                    log.error("Could not save the final segment: %s", _fexc)
        elif self.segment_open:
            # Pipe open but no frames written. Discard cleanly.
            self.encoder.abort_segment()

    def _release_resources(self) -> None:
        """Every step runs even if an earlier one fails, so nothing leaks."""
        _quietly("release the source", self.src.release)
        if self.obj_filter is not None:
            _quietly("reset suppression", self.obj_filter.reset_suppression)
        if self.o.show_preview:
            _quietly("close preview windows", cv2.destroyAllWindows)
        if self.demo_writer is not None:
            _quietly("close the demo writer", self.demo_writer.close)
        _quietly("storage report",
                 lambda: log.info("Storage report: %s", self.encoder.get_storage_report()))


def run_pipeline(
    input_source,
    camera_id: str = "cam_00",
    output_dir: str = "outputs/",
    segment_seconds: int = 60,
    bg_method: str = "MOG2",
    show_preview: bool = False,
    warmup_frames: int = 120,
    enhance: bool = False,
    enhance_scale: int = 4,
    mode: str = "mode0",
    demo: bool = False,
    enhance_model: str = "bicubic",
    encrypt: bool = False,
    encrypt_password: str | None = None,
    encrypt_key_file: str | None = None,
    mode2_clean_seconds: float = 1.0,
    mode2_background_lag_seconds: float = 1.5,
    enhance_every_n: int = 1,
    enhance_max_roi_px: int = 200,
    enhance_device: str = "auto",
    upscale_output: bool = False,
    object_filter: bool | None = None,
    filter_confidence: float = 0.30,
    stop_event=None,
    codec: str | None = None,
    crf: int = None,
    background_crf: int | None = None,
    verbose: bool = False,
    max_bitrate_kbps: int = 0,
    denoise: str = "auto",
    roi_qp: bool = False,
    gop_seconds: int = 20,
    target_vmaf: float | None = None,
    use_pose_classification: bool = False,
    pose_confidence: float = 0.25,
    overlays: bool = False,
):
    """
    Main pipeline loop.

    Reads frames from a camera or video file, runs background subtraction on each
    frame, accumulates frames in memory, then encodes each segment with ROI-aware
    compression (foreground at high quality, background at low quality).

    Uses FrameSource to transparently support both video files and CDnet-style
    image sequence folders. If the source provides a temporal_roi (CDnet), the
    warmup_frames argument is overridden with the scene's recommended warmup count
    so benchmark results are comparable to published CDnet scores.

    WARMUP PERIOD:
    MOG2 and KNN both need time to build an accurate background model. During the
    first `warmup_frames` frames the mask output is essentially noise. The fix:
    feed frames through the subtractor during warmup and keep every one of them
    whole, since it cannot yet say what moves. Mode 0 writes them without
    boxes; modes 1 to 3 write the full picture.

    INTERMEDIATE FORMAT:
    Frames are piped to FFmpeg via stdin as they are read. There is no lossy
    intermediate file and no in-memory segment buffer.

    MODES:
    mode0 (default): All post-warmup frames are buffered and encoded. Baseline
                     H.264 dual-CRF ROI encoding on every frame.
    mode1:           Frame gating. Only frames with detected foreground
                     activity are buffered. Segments are formed from active
                     frames only, reducing storage when the scene is mostly
                     static.
    mode2:           Background keyframe plus object patches. Every frame is
                     kept; each is built by compositing the detected bounding
                     boxes over the latest clean background frame, so a frame
                     with no objects is just the clean background.
    mode3:           Object-only output. Like mode1, only frames with a
                     detected object are kept, and pixels outside each detected
                     bounding box are blacked out before encoding. Empty
                     frames would be plain black, so they are dropped.

    Args:
        input_source: Camera index (int) or video file / CDnet scene path (str).
        camera_id: Identifier for this camera. Used in output filenames and the
                   SQLite metadata index. Sanitized to prevent path traversal.
        output_dir: Directory where compressed output segments are written.
        segment_seconds: How many seconds of footage to accumulate before
                         flushing and encoding one segment.
        bg_method: Which background subtraction algorithm to use.
                   "MOG2" is the recommended default for outdoor static cameras.
        show_preview: Display a live preview window with bounding boxes drawn.
                      Disable this on headless servers.
        warmup_frames: Number of frames to feed through the background model
                       before beginning to encode output. Default 120 frames
                       (approximately 4 seconds at 30fps). Increase to 250-500
                       for scenes with complex dynamic backgrounds (trees, flags).
        demo: Demo mode toggle
        mode: Compression mode. "mode0" encodes all frames; "mode1" gates on
              foreground activity; "mode2" composites foreground bbox patches
              over a clean background; "mode3" encodes foreground bbox pixels
              on a highly-compressible black canvas.
        enhance: When True, apply super-resolution sharpening to foreground ROIs
                 before writing each frame to the segment buffer. Requires
                 Real-ESRGAN weights in models/ (falls back to bicubic if absent).
                 Adds per-frame CPU cost; not recommended for real-time sources.
        enhance_scale: Intermediate upscale factor used by the Enhancer.
                       Default 4 (matches RealESRGAN_x4plus weights).
        encrypt: If True, encrypt each output segment with AES-256-GCM after
                 encoding. Requires `encrypt_password` or `encrypt_key_file`.
                 The plaintext .mp4 is deleted; only the .mp4.enc file is kept.
                 Requires the `cryptography` package.
        encrypt_password: Passphrase for AES key derivation (PBKDF2-HMAC-SHA256,
                          600,000 iterations). Mutually exclusive with
                          encrypt_key_file.
        encrypt_key_file: Path to a file containing a raw 32-byte AES-256 key.
                          Mutually exclusive with encrypt_password.
        mode2_clean_seconds: Number of consecutive skipped/empty seconds
                             required before a frame can refresh the mode2
                             background keyframe. Default 1.0 seconds.
        mode2_background_lag_seconds: When a clean skip ends, pick the clean
                                      background frame from this many seconds
                                      before the end of the skip. Default 1.5.
    """
    # Every parameter, by name, for the run object (nothing else is local yet).
    _PipelineRun(SimpleNamespace(**locals())).run()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Selective compression pipeline")
    parser.add_argument("--input", default=0, help="Camera index or video file path")
    parser.add_argument("--camera-id", default="cam_00")
    parser.add_argument("--output", default="outputs/")
    parser.add_argument("--segment", type=int, default=60, help="Segment duration in seconds")
    parser.add_argument("--method", default="MOG2", choices=["MOG2", "KNN", "GMG"])
    parser.add_argument(
        "--mode",
        default="mode0",
        choices=["mode0", "mode1", "mode2", "mode3"],
        help=(
            "Pipeline mode: "
            "mode0 = continuous stream, "
            "mode1 = event recording with foreground activity, "
            "mode2 = background keyframe plus bbox patches, "
            "mode3 = object-only bbox pixels on black canvas"
        ),
    )
    parser.add_argument("--demo", action="store_true", help="Write demo JSONL metadata")
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--burn-boxes", action="store_true",
                        help="Draw boxes, mode and time into the saved video.")
    parser.add_argument(
        "--warmup",
        type=int,
        default=120,
        help="Warmup frames before encoding starts. Overridden by CDnet temporalROI if available.",
    )
    parser.add_argument(
        "--enhance",
        action="store_true",
        help="Apply super-resolution sharpening to foreground ROIs before encoding.",
    )
    parser.add_argument(
        "--enhance-model",
        default="bicubic",
        help="Enhancement model: bicubic, realesrgan, realesrgan_onnx or a dnn_superres name; falls back to bicubic when its weights are missing.",
    )
    parser.add_argument(
        "--enhance-scale",
        type=int,
        default=4,
        choices=[2, 4],
        help="Upscale factor for --enhance.",
    )
    parser.add_argument(
        "--encrypt",
        action="store_true",
        help="Encrypt each output segment with AES-256-GCM. Requires --password or --key-file.",
    )
    parser.add_argument(
        "--mode2-clean-seconds",
        type=float,
        default=1.0,
        help="Consecutive detection-free seconds before mode2 refreshes the clean background.",
    )
    parser.add_argument("--password", default=None, help="Passphrase for AES-256-GCM encryption (PBKDF2).")
    parser.add_argument("--key-file", default=None, help="Path to raw 32-byte AES-256 key file.")
    # R4 Phase 2 encoder knobs (docs/RESEARCH-COMPRESSION.md)
    parser.add_argument("--codec", default=None,
                        help="Encoder: libx264/libx265/libsvtav1/libaom-av1 or "
                             "h264_nvenc/hevc_nvenc/av1_nvenc (GPU). Unknown/missing -> libx264.")
    parser.add_argument("--crf", type=int, default=None, help="Foreground CRF override (mode default if unset).")
    parser.add_argument("--max-bitrate-kbps", type=int, default=0,
                        help="Storage cap in kbps (capped CRF). 0 = cap at the source file's own bitrate.")
    parser.add_argument("--gop-seconds", type=int, default=20,
                        help="Keyframe interval in seconds (long GOP for static cameras). 0 = ffmpeg default.")
    parser.add_argument("--denoise", default="auto", choices=["", "auto", "hqdn3d", "atadenoise"],
                        help="Pre-encode denoiser. auto = on for night/IR footage only (default); empty = off.")
    parser.add_argument("--roi-qp", action="store_true",
                        help="Encoder-level ROI (x264/x265 only): degrade long-static areas via addroi.")
    parser.add_argument("--target-vmaf", type=float, default=None,
                        help="Target perceptual quality (VMAF 85-97, e.g. 93) instead of a "
                             "fixed CRF. Sample-searches the smallest CRF that clears the "
                             "target; falls back to the fixed CRF if VMAF is unavailable.")
    parser.add_argument("--mode2-background-lag-seconds", type=float, default=1.5,
                        help="Mode 2: how far back to pick the clean background frame "
                             "when a skip ends.")
    args = parser.parse_args()

    input_src = args.input
    if input_src != 0:
        input_src = int(input_src) if str(input_src).isdigit() else input_src

    try:
        run_pipeline(
            overlays=args.burn_boxes,
            input_source=input_src,
            camera_id=args.camera_id,
            output_dir=args.output,
            segment_seconds=args.segment,
            bg_method=args.method,
            show_preview=args.preview,
            warmup_frames=args.warmup,
            enhance=args.enhance,
            enhance_scale=args.enhance_scale,
            mode=args.mode,
            demo=args.demo,
            enhance_model=args.enhance_model,
            encrypt=args.encrypt,
            encrypt_password=args.password,
            encrypt_key_file=args.key_file,
            mode2_clean_seconds=args.mode2_clean_seconds,
            mode2_background_lag_seconds=args.mode2_background_lag_seconds,
            codec=args.codec,
            crf=args.crf,
            max_bitrate_kbps=args.max_bitrate_kbps,
            gop_seconds=args.gop_seconds,
            denoise=args.denoise,
            roi_qp=args.roi_qp,
            target_vmaf=args.target_vmaf,
        )
    except KeyboardInterrupt:
        raise SystemExit(130)
