"""
Pipeline background-thread runner and the live frame/segment counters,
extracted from surveillance/server/app.py.

`_run_pipeline_thread` is the target of the worker thread spawned by
/api/start. It seeds surveillance.server.state._status, starts the per-mode CPU sampler,
monkeypatches FrameSource/ROIEncoder to count frames/segments, runs the core
run_pipeline(), and restores the patches on exit. The rebindable handles
(_pipeline_thread / _stop_event / _active_encoder) live here and are forwarded
from surveillance.server.app so the /api/start and /api/stop routes
and the test suite (which sets gui_module._pipeline_thread = None and
monkeypatches gui_module._run_pipeline_thread) share one live value.

Imports surveillance.server.state, surveillance.server.logging_setup, the gui_state_persist / cpu_sampler
services (acyclic service->service), and surveillance.engine.pipeline.pipeline.run_pipeline.

Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - pipeline-runner extraction).
"""

import subprocess
import threading
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

from surveillance.telemetry.redact import scrub_url_credentials
from surveillance.server.state import _state_lock, _status
from surveillance.server.logging_setup import log
from surveillance.server.services.gui_state_persist import _save_gui_state
from surveillance.server.services.cpu_sampler import _start_cpu_sampler, _stop_cpu_sampler
from surveillance.server.services import live_metrics

from surveillance.engine.pipeline.pipeline import run_pipeline
from surveillance.engine import gpu_use

# Repo root (…/src/surveillance/server/services/pipeline_runner.py -> parents[4]); default fallback.
_ROOT = Path(__file__).resolve().parents[4]

# Rebindable handles. Forwarded from surveillance.server.app so routes/tests share one value.
_pipeline_thread: threading.Thread | None = None
_stop_event: threading.Event | None = None
_active_encoder = None   # set by _patched_re_init so stop can abort a hung FFmpeg pipe


# FrameSource.read() is wrapped at runtime so the GUI can count decoded frames
# without touching the core pipeline code.

def _patch_frame_source(src_obj, live=None):
    """Count successful reads into _status['frame_count'] and publish total_frames.

    total_frames is 0 for live cameras/RTSP; the progress bar shows a spinner.
    """
    total = getattr(src_obj, "total_frames", 0) or 0
    with _state_lock:
        _status["total_frames"] = int(total)
    if live is not None:
        live.source_fps = float(getattr(src_obj, "fps", 0) or 0)

    original_read = src_obj.read

    def _counted_read():
        ret, frame = original_read()
        if ret:
            with _state_lock:
                _status["frame_count"] += 1
            if live is not None:
                live.saw_frame(frame)
        return ret, frame

    src_obj.read = _counted_read
    return src_obj


# ROIEncoder.finish_segment() is the one call every streamed segment goes
# through (encode_segment() is legacy and never called), so wrapping it is what
# makes the dashboard's "segments written" counter honest. The same hook
# publishes encoder.encryption_failures so a failed encryption is visible.

def _patch_encoder(enc_obj):
    original_finish = enc_obj.finish_segment

    def _counted_finish(*args, **kwargs):
        result = original_finish(*args, **kwargs)
        with _state_lock:
            _status["segment_count"] += 1
            # Remember each playable clip so the dashboard can offer it while
            # the rest of the run is still compressing. Encrypted clips
            # (.enc) cannot be played in a browser, so they are skipped.
            try:
                fp = str(result.get("file_path") or "")
            except AttributeError:
                fp = ""
            if fp and not fp.lower().endswith(".enc"):
                files = list(_status.get("segment_files") or [])
                files.append(fp)
                _status["segment_files"] = files[-20:]
            _status["encryption_failures"] = getattr(enc_obj, "encryption_failures", 0)
        return result

    enc_obj.finish_segment = _counted_finish
    return enc_obj


# Opt-in usage stats (TASK 5.2)

def _ingestion_path(input_source) -> str:
    """Classify the source into a coarse, non-identifying ingestion category."""
    s = str(input_source).strip().lower()
    if s.startswith("rtsp://"):
        return "rtsp"
    # numeric (webcam index), http(s), or a local path all fall under "file"
    # here - we deliberately don't distinguish further (no path detail leaves).
    return "file"


def _record_encode_stat(config: dict, success: bool, error: BaseException = None) -> None:
    """Record an anonymous encode outcome IF the user opted in (else no-op).

    Only categorical, non-identifying fields leave: preset, mode, codec, the
    success flag, an error *category*, and the ingestion path. usage_stats
    re-validates and scrubs everything; this never raises.
    """
    try:
        from surveillance.engine.pipeline.presets import PRESETS
        from surveillance.telemetry import usage_stats
        usage_stats.register_preset_keys(PRESETS)
        category = "none"
        if not success:
            name = type(error).__name__.lower() if error is not None else ""
            if "timeout" in name:
                category = "timeout"
            elif any(k in name for k in ("io", "os", "file", "permission")):
                category = "io"
            else:
                category = "encode"
        usage_stats.record_event(
            "encode",
            preset=config.get("preset"),
            mode=config.get("mode", "mode0"),
            codec=config.get("codec") or "auto",
            success=bool(success),
            error_category=category,
            ingestion_path=_ingestion_path(config.get("input_source", "")),
        )
    except Exception:  # noqa: BLE001 - telemetry must never affect the pipeline
        pass


def _run_pipeline_thread(config: dict, stop_event: threading.Event) -> None:
    """Target function for the pipeline background thread."""
    with _state_lock:
        _status["running"] = True
        _status["frame_count"] = 0
        _status["segment_count"] = 0
        _status["segment_files"] = []
        _status["total_frames"] = 0
        _status["error"] = None
        _status["start_time"] = time.time()
        _status["output_note"] = None
        # Merge, never replace: the request config has no encrypted_dir,
        # library_folder, autocompress or retention, which Setup persisted.
        _status.setdefault("config", {}).update(config)
        # Cleared here for the same reason as enhancer_backend just below: a
        # stale failure count from a previous encrypted run must never leak
        # into a fresh run, encrypted or not.
        _status["encryption_failures"] = 0
        # Cleared here, filled in by the Enhancer patch below once (and if)
        # this run actually constructs one - stale values from a previous
        # run must never leak into a run that isn't enhancing at all.
        _status["enhancer_backend"] = None

    # Persist the chosen output_dir so the GUI can re-find segments after
    # a server restart.
    _save_gui_state()

    # Samples are labelled with the mode and written next to this run's
    # segments as a per-clip cpu_stats.json.
    _start_cpu_sampler(config.get("mode", "mode0"), output_dir=config.get("output_dir"))

    gpu_use.start()
    live = live_metrics.begin(str(config.get("input_source", "")), lambda: _active_encoder)

    log.info("━" * 60)
    log.info("GUI PIPELINE START")
    log.info(f"  Input:   {scrub_url_credentials(config.get('input_source', '0'))}")
    log.info(f"  Mode:    {config.get('mode', 'mode0')}")
    log.info(f"  Output:  {config.get('output_dir', 'outputs/')}")
    log.info("━" * 60)

    _orig_fs_init = None
    _orig_re_init = None
    _orig_enh_init = None
    try:
        # Imported here, not at module top, so the classes can be wrapped.
        import surveillance.media.frame_source as _fs
        import surveillance.engine.compression.roi_encoder as _re

        _orig_fs_init = _fs.FrameSource.__init__
        _orig_re_init = _re.ROIEncoder.__init__

        def _patched_fs_init(self_inner, *a, **kw):
            _orig_fs_init(self_inner, *a, **kw)
            _patch_frame_source(self_inner, live)

        def _patched_re_init(self_inner, *a, **kw):
            global _active_encoder
            _orig_re_init(self_inner, *a, **kw)
            _patch_encoder(self_inner)
            _active_encoder = self_inner   # expose to stop handler

        _fs.FrameSource.__init__ = _patched_fs_init
        _re.ROIEncoder.__init__ = _patched_re_init

        # Publish the Enhancer's REAL resolved backend ("realesrgan-<device>"
        # or "bicubic"): the requested enhance_model silently falls back to
        # bicubic when Real-ESRGAN isn't installed.
        import surveillance.engine.enhancement.enhancer as _enh

        _orig_enh_init = _enh.Enhancer.__init__

        def _patched_enh_init(self_inner, *a, **kw):
            _orig_enh_init(self_inner, *a, **kw)
            with _state_lock:
                _status["enhancer_backend"] = self_inner.backend

        _enh.Enhancer.__init__ = _patched_enh_init

        from surveillance.engine.detection.onnx_backend import set_detector_size
        set_detector_size(config.get("detector_size"))

        run_pipeline(
            input_source=config.get("input_source", 0),
            camera_id=config.get("camera_id", "cam_00"),
            output_dir=config.get("output_dir", str(_ROOT / "outputs")),
            segment_seconds=int(config.get("segment_seconds", 60)),
            bg_method=config.get("bg_method", "MOG2"),
            mode=config.get("mode", "mode0"),
            demo=False,          # demo metadata not needed from GUI
            show_preview=False,
            warmup_frames=int(config.get("warmup_frames", 120)),
            enhance=config.get("enhance", False),
            enhance_model=config.get("enhance_model", "bicubic"),
            enhance_scale=int(config.get("enhance_scale", 4)),
            enhance_every_n=int(config.get("enhance_every_n", 1)),
            enhance_max_roi_px=int(config.get("enhance_max_roi_px", 200)),
            enhance_device=config.get("enhance_device", "auto"),
            upscale_output=config.get("upscale_output", False),
            encrypt=config.get("encrypt", False),
            encrypt_password=config.get("encrypt_password") or None,
            encrypt_key_file=config.get("encrypt_key_file") or None,
            object_filter=config.get("object_filter", True),
            use_pose_classification=bool(config.get("use_pose_classification", False)),
            overlays=bool(config.get("overlays", False)),
            filter_confidence=float(config.get("filter_confidence", 0.30)),
            stop_event=stop_event,
            # "auto" / None -> run_pipeline picks the per-mode default codec
            # (H.264 for mode0/1, AV1 for mode2/3); explicit values pass through.
            codec=config.get("codec"),
            crf=config.get("crf"),
            background_crf=config.get("background_crf"),
            verbose=bool(config.get("verbose", False)),
            # R4 Phase 2 encoder knobs (docs/RESEARCH-COMPRESSION.md).
            max_bitrate_kbps=int(config.get("max_bitrate_kbps", 0) or 0),
            denoise=config.get("denoise", "auto"),
            roi_qp=bool(config.get("roi_qp", False)),
            gop_seconds=int(config.get("gop_seconds", 20)
                            if config.get("gop_seconds") is not None else 20),
            # R5 TASK 5.1: target perceptual quality instead of a fixed CRF.
            # None keeps today's fixed-CRF behaviour exactly.
            target_vmaf=config.get("target_vmaf"),
        )
        _record_encode_stat(config, success=True)
        # Register file-input outputs in the compressed index so a dashboard or
        # phone compress shows up in the Library's COMPRESSED view, just like
        # auto-compress output. Interrupted runs are skipped, and the helper
        # ffprobe-verifies first, so a broken output is never indexed.
        if not stop_event.is_set():
            if _record_compressed_outputs(config) == "larger":
                with _state_lock:
                    _status["output_note"] = LARGER_NOTE

    except Exception as exc:
        log.error(f"Pipeline error: {exc}", exc_info=True)
        with _state_lock:
            _status["error"] = str(exc)
        _record_encode_stat(config, success=False, error=exc)
    finally:
        # Always restore the patches, even if run_pipeline raised. Each _orig_*
        # is only set after its module imported, so the module name is bound.
        if _orig_fs_init is not None:
            _fs.FrameSource.__init__ = _orig_fs_init
        if _orig_re_init is not None:
            _re.ROIEncoder.__init__ = _orig_re_init
        if _orig_enh_init is not None:
            _enh.Enhancer.__init__ = _orig_enh_init

        with _state_lock:
            _run_error = _status.get("error")
            _run_started = _status.get("start_time")
            _run_frames = _status.get("frame_count", 0)
            _run_segments = _status.get("segment_count", 0)
            _run_output_note = _status.get("output_note")
        # Record BEFORE flipping running=False: the UI shows the completion
        # summary on the running->stopped transition, so the history entry
        # must already be readable when /api/status first reports stopped.
        _record_job_history(config, stop_event, _run_started, _run_error,
                            _run_frames, _run_segments,
                            output_note=_run_output_note)
        with _state_lock:
            _status["running"] = False
        global _active_encoder
        live.finish()
        _active_encoder = None
        _stop_cpu_sampler()
        log.info("Pipeline stopped.")


def _fresh_outputs(out_dir: Path, cam: str, started: float) -> list:
    """(mtime, path) of non-empty videos this camera wrote since the run began."""
    vid_exts = {".mp4", ".mkv", ".avi", ".mov", ".webm"}
    found = []
    for p in out_dir.glob(f"{cam}_*"):
        if p.suffix.lower() not in vid_exts:
            continue
        try:
            if not p.is_file():
                continue
            st = p.stat()
        except OSError:
            continue
        if st.st_mtime >= started - 2.0 and st.st_size > 0:
            found.append((st.st_mtime, p))
    return found


def _has_video_stream(path: Path) -> bool:
    """True when ffprobe decodes a video stream from ``path``."""
    from surveillance.media.ffmpeg import ffprobe_path, LOCAL_INPUT_PROTOCOLS
    probe = subprocess.run(
        [ffprobe_path(), *LOCAL_INPUT_PROTOCOLS, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, timeout=30,
    )
    return probe.returncode == 0 and "video" in (probe.stdout or "")


def _record_compressed_outputs(config: dict) -> None:
    """Pair a completed file-input run's outputs with their source in the
    compressed index, so the Library classifies them as "compressed".

    Only runs for a real source FILE (webcam indices and stream URLs have no
    source file to pair). Each candidate output must be a video written after
    the run started, carry this run's camera_id prefix, and pass an ffprobe
    decode check, the same bar auto-compress applies before it records. The
    index keys on the SOURCE, so a multi-segment run records its newest
    segment; that is the entry the COMPRESSED view needs to show the result.
    Best effort by design: never raises into the pipeline thread.
    Author: Bloodawn (KheivenD), 2026-08-16 (M4 follow-up).
    """
    try:
        raw = config.get("input_source")
        if not isinstance(raw, str) or not raw.strip():
            return
        src = Path(raw)
        if not src.is_file():
            return
        out_dir = Path(config.get("output_dir", "") or "")
        cam = str(config.get("camera_id", "cam_00"))
        if not out_dir.is_dir():
            return
        with _state_lock:
            started = float(_status.get("start_time") or 0.0)
        from surveillance.storage import compressed_index as cidx
        candidates = _fresh_outputs(out_dir, cam, started)
        if not candidates:
            return
        # Mode 0 skips the encoder's bitrate cap, so a low-bitrate source can be
        # re-encoded larger. Do not present that as a compressed copy. The file
        # is left on disk (the user ran this by hand); it is only not indexed.
        try:
            src_size = src.stat().st_size
            out_total = sum(p.stat().st_size for _, p in candidates)
        except OSError:
            src_size = out_total = 0
        if src_size > 0 and out_total >= src_size:
            log.warning("Output for %s is not smaller than the source (%d >= %d "
                        "bytes); not indexing it as compressed.",
                        src.name, out_total, src_size)
            return "larger"
        output = max(candidates, key=lambda c: c[0])[1]
        if not _has_video_stream(output):
            log.warning("Not indexing unverified output %s", output.name)
            return
        cidx.record(src, output, mode=config.get("mode"), output_bytes=out_total,
                    outputs=[p for _, p in candidates])
        log.info("Compressed index: %s -> %s", src.name, output.name)
    except Exception as exc:  # noqa: BLE001 - best effort
        log.warning("Compressed-index recording skipped: %s", exc)


NO_FRAMES_NOTE = (
    "No frames could be read from the source, so nothing was compressed. "
    "Check that the path is right and the file is a supported video."
)
NO_CLIPS_NOTE = (
    "The video was read, but no clips were written. Modes 1 to 3 only keep "
    "footage where a moving target is detected, and none was found. Lower the "
    "sensitivity, or use Mode 0 to keep every frame."
)


LARGER_NOTE = (
    "The compressed file came out larger than the original, so it does not "
    "count as space saved and your original is untouched. Try a different mode."
)


def no_output_note(status, frames, segments):
    """Plain-language reason a finished run produced nothing, else None."""
    if status != "completed" or segments:
        return None
    return NO_CLIPS_NOTE if frames else NO_FRAMES_NOTE


def _run_outputs(config, started) -> list:
    """Video files this run wrote: files under output_dir modified since start.

    Newest first, capped. Plain mtime scan so it works for every mode and for
    encrypted (.enc) output alike. Never raises.
    """
    try:
        out_dir = Path(str(config.get("output_dir") or ""))
        if not out_dir.is_dir() or not started:
            return []
        found = []
        for p in out_dir.rglob("*"):
            if p.suffix.lower() not in (".mp4", ".mkv", ".enc") or not p.is_file():
                continue
            if "Decrypted" in p.parts:
                continue
            try:
                m = p.stat().st_mtime
            except OSError:
                continue
            if m >= float(started) - 2:
                found.append((m, str(p.resolve())))
        found.sort(reverse=True)
        return [f for _, f in found[:25]]
    except Exception:  # noqa: BLE001
        return []


def _speed_numbers(src, frames, started, ended):
    """Video length, wall time and realtime factor for one run. Never raises.

    video_seconds is frames processed divided by the source frame rate, so a
    run stopped half way reports the half it actually did. realtime_x above
    1.0 means the run finished faster than the video plays.
    """
    out = {}
    try:
        wall = float(ended) - float(started)
        fps = 0.0
        try:
            import cv2
            if os.path.isfile(src):
                cap = cv2.VideoCapture(src)
                try:
                    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
                finally:
                    cap.release()
        except Exception:  # noqa: BLE001
            fps = 0.0
        n = int(frames or 0)
        if fps > 0 and n > 0 and wall > 0:
            vs = n / fps
            out = {"video_seconds": round(vs, 2),
                   "wall_seconds": round(wall, 2),
                   "realtime_x": round(vs / wall, 2),
                   # compression time divided by video time: 0.5 means the
                   # run took half as long as the video plays.
                   "time_ratio": round(wall / vs, 3)}
    except Exception:  # noqa: BLE001
        out = {}
    return out


def _job_label(src: str) -> str:
    """A history label for a source that never carries a camera password.

    A URL gets its host plus last path segment (``Path(url).name`` of a URL
    with no path is the whole ``user:pass@host``); anything else is scrubbed.
    """
    if "://" in src:
        parts = urlsplit(src)
        host = parts.hostname or "camera"
        last = parts.path.rstrip("/").rsplit("/", 1)[-1]
        return f"{host}/{last}" if last else host
    safe = scrub_url_credentials(src, keep_username=False)
    userinfo, at, rest = safe.rpartition("@")
    if at and not any(sep in userinfo for sep in "/\\"):
        safe = rest  # a bare "user:pass@host" with no scheme
    return Path(safe).name if ("/" in safe or "\\" in safe) else f"source {safe}"


def _record_job_history(config, stop_event, started, error, frames, segments,
                        output_note=None):
    """Persist this run to the job history (R4 Phase 1). Never raises."""
    try:
        from surveillance.server.services import job_history
        src = str(config.get("input_source", "0"))
        label = _job_label(src)
        # Stop wins over error: aborting mid-flush often surfaces as a broken
        # FFmpeg pipe, and a user-requested STOP must never be reported as a
        # failed job (the exception is still in the log).
        if stop_event is not None and stop_event.is_set():
            status = "stopped"
            error = None
        elif error:
            status = "error"
        else:
            status = "completed"
        outs = _run_outputs(config, started)
        bytes_out = 0
        for o in outs:
            try:
                bytes_out += os.path.getsize(o)
            except OSError:
                pass
        try:
            bytes_in = os.path.getsize(src) if os.path.isfile(src) else 0
        except OSError:
            bytes_in = 0
        ended = time.time()
        speed = _speed_numbers(src, frames, started, ended)
        job_history.record_job(
            "pipeline",
            label=label,
            bytes_in=bytes_in,
            bytes_out=bytes_out,
            started_at=started,
            ended_at=ended,
            status=status,
            counts={"frames": int(frames or 0), "segments": int(segments or 0),
                    "mode": config.get("mode", "mode0"),
                    # Preset name (left out when the run used a bare mode), so
                    # Recent Jobs can filter by preset.
                    **({"preset": str(config["preset"])} if config.get("preset") else {}),
                    # Whether the YOLO class gate was asked for, so the Metrics
                    # speed table can show speed with YOLO on, per mode.
                    "yolo": bool(config.get("object_filter", True)),
                    **speed,
                    **gpu_use.job_counts(),
                    # M4 job registry: lets a client correlate this history
                    # entry with the job_id it got back from /api/start.
                    "job_id": config.get("job_id"),
                    "note": no_output_note(status, frames, segments),
                    **({"larger_note": output_note} if output_note else {})},
            error=error,
            outputs=outs,
        )
    except Exception:  # noqa: BLE001 - history must never affect the pipeline
        pass
