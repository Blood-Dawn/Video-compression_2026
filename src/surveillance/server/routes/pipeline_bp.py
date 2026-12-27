"""
Pipeline control: status, recent jobs, start and stop.
Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - blueprints).
"""

import math
import re
import threading
import time
import uuid as _uuid
from pathlib import Path
from urllib.parse import urlparse

from flask import has_request_context, Blueprint, jsonify, request

from surveillance.server.state import (_state_lock, _status)
from surveillance.server.services.idempotency import idempotent
from surveillance.server.logging_setup import log
from surveillance.server.security.auth import SCHEME_BEARER, current_auth_scheme
from surveillance.server.security.path_safety import (_safe_output_dir, allowed_media_roots,
                                      confine_to_allowed, is_safe_input_source,
                                      redact_input_source)
from surveillance.server.services.cloud_detection import _default_output_dir
from surveillance.server.services import pipeline_runner as _pipeline_runner
from surveillance.server.services import job_history as _job_history
from surveillance.server.services.pipeline_runner import _run_pipeline_thread

pipeline_bp = Blueprint("pipeline", __name__)

_CAMERA_ID_RE = re.compile(r"^[a-zA-Z0-9_\-]{1,64}$")
_LIVE_URL_RE = re.compile(r"^(rtsp|rtsps|rtmp|http|https)://", re.I)
# How long STOP waits for a live camera's last segment to be saved.
_LIVE_STOP_GRACE_SECONDS = 45

# Supported VMAF target band, taken from the search module so the route and the
# searcher cannot drift apart.
from surveillance.engine.compression.roi_encoder import (CRF_USER_MAX, CRF_USER_MIN,
                                                        _ffmpeg_encoder_usable)
from surveillance.config import default_codec_for_mode
from surveillance.engine.compression.vmaf_target import TARGET_VMAF_MIN as _TARGET_VMAF_MIN
from surveillance.engine.compression.vmaf_target import TARGET_VMAF_MAX as _TARGET_VMAF_MAX


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    """Coerce ``value`` to an int in [lo, hi], or ``default`` if unparseable.

    Sanitises encoder knobs from the request body so a bad or oversized value
    never reaches the FFmpeg command line.
    """
    try:
        s = str(value).strip()
        if s == "" or value is None:
            return default
        f = float(s)
        # int(float("inf")) raises OverflowError, and nan has no int at all.
        if not math.isfinite(f):
            return default
        return max(lo, min(hi, int(f)))
    except (TypeError, ValueError, OverflowError):
        return default


def _clamp_float_or_none(value, lo: float, hi: float):
    """Coerce ``value`` to a float in [lo, hi], or None when unset/unparseable.

    target_vmaf is optional: None means "keep the fixed CRF", so an absent or
    garbage value (including inf/nan) resolves to None, never a 500.
    """
    try:
        if value is None:
            return None
        s = str(value).strip()
        if s == "":
            return None
        f = float(s)
        if not math.isfinite(f):
            return None
        return max(lo, min(hi, f))
    except (TypeError, ValueError, OverflowError):
        return None


def _public_config(cfg: dict) -> dict:
    """A copy of a pipeline config that is safe to send to any client.

    Device tokens can read /api/status, and a token is a weaker credential
    than the dashboard password. The encryption password is dropped (only
    whether one was set survives), and the camera password in an RTSP
    input_source is redacted.
    """
    out = dict(cfg)
    if "encrypt_password" in out:
        out["encrypt_password_set"] = bool(out.pop("encrypt_password"))
    if out.get("input_source") is not None:
        out["input_source"] = redact_input_source(out["input_source"])
    return out


@pipeline_bp.route("/api/status")
def api_status():
    with _state_lock:
        snap = dict(_status)

    elapsed = None
    fps = None
    progress_pct = None
    eta_seconds = None
    if snap["start_time"] and snap["running"]:
        elapsed = round(time.time() - snap["start_time"], 1)
        fc = snap["frame_count"]
        fps = round(fc / elapsed, 1) if elapsed > 0 else 0.0
        total = snap.get("total_frames", 0)
        if total and total > 0:
            progress_pct = round(min(fc / total * 100, 100), 1)
            remaining_frames = max(0, total - fc)
            eta_seconds = round(remaining_frames / fps, 0) if fps and fps > 0 else None

    # The snapshot is a shallow copy, so the config dicts are copied before
    # scrubbing; the running pipeline still needs the real values.
    for key in ("config", "last_config"):
        if isinstance(snap.get(key), dict):
            snap[key] = _public_config(snap[key])

    return jsonify({
        **snap,
        "elapsed_seconds": elapsed,
        "fps": fps,
        "progress_pct": progress_pct,
        "eta_seconds": int(eta_seconds) if eta_seconds is not None else None,
    })


@pipeline_bp.route("/api/jobs/recent")
def api_jobs_recent():
    """Recent finished jobs (manual runs + auto-compress batches), newest first.

    A persistent job record the operator can audit later; also feeds the
    completion-summary modal. ?limit=N caps the list (default 20).
    """
    limit = request.args.get("limit", 20, type=int)
    jobs = _job_history.recent_jobs(limit=limit)
    from urllib.parse import quote
    for j in jobs:
        files = []
        for raw in (j.get("outputs") or []):
            try:
                p = Path(str(raw))
                exists = p.is_file()
                enc = p.suffix.lower() == ".enc"
                files.append({
                    "path": str(p),
                    "name": p.name,
                    "exists": exists,
                    "encrypted": enc,
                    "size": p.stat().st_size if exists else 0,
                    "url": (f"/api/media?path={quote(str(p))}"
                            if exists and not enc and p.suffix.lower() in
                            (".mp4", ".webm", ".mov", ".avi") else None),
                })
            except OSError:
                continue
        j["files"] = files
    return jsonify({"jobs": jobs})


def _parse_input_source(data: dict):
    """Resolve the request's input_source. Returns (value, error_message).

    A digit string is a camera index (int); anything else is a path or URL,
    which must pass the SSRF guard (SEC-013: blocks file:// and
    cloud-metadata or link-local targets that cv2.VideoCapture would open).
    """
    raw_input = str(data.get("input_source", "0")).strip()
    try:
        return int(raw_input), None
    except ValueError:
        pass
    ok, why = is_safe_input_source(raw_input)
    if not ok:
        return None, f"input_source not allowed: {why}"
    try:
        return _confine_source_for_device_token(raw_input), None
    except (ValueError, OSError):
        return None, f"input_source {_OUTSIDE_MEDIA_ROOTS}"


_OUTSIDE_MEDIA_ROOTS = "must be inside one of your media folders"


def _confine_for_device_token(path: str):
    """``path`` resolved inside the media roots when a device token is calling.

    A paired phone may not choose where files go or probe arbitrary paths, so
    its paths are confined and a refusal is one identical message whether the
    path exists or not. The dashboard password keeps its free choice.
    """
    if not has_request_context() or current_auth_scheme() != SCHEME_BEARER:
        return path
    return str(confine_to_allowed(path, allowed_media_roots()))


def _confine_source_for_device_token(source: str) -> str:
    """Like _confine_for_device_token, for an input_source.

    Only a local file is confined: a camera index or a stream URL passes. A
    scheme of one letter is a Windows drive, so it is a file.
    """
    if source.isdigit() or len(urlparse(source).scheme) > 1:
        return source
    return _confine_for_device_token(source)


def _validate_encrypt_inputs(data: dict):
    """Check the encryption key file and credentials.

    Returns (encrypt_key_file, error_message); the key file comes back as a
    resolved path string or None. Rejects encrypt=True with no credential:
    otherwise the encoder writes plaintext while the dashboard's ENCRYPT chip
    claims it is encrypted.
    """
    encrypt_key_file = str(data.get("encrypt_key_file") or "").strip() or None
    if encrypt_key_file:
        try:
            kf = Path(_confine_for_device_token(encrypt_key_file)).resolve()
        except (ValueError, OSError):
            return None, f"encrypt_key_file {_OUTSIDE_MEDIA_ROOTS}"
        if not kf.exists():
            return None, f"encrypt_key_file not found: {kf}"
        if not kf.is_file():
            return None, "encrypt_key_file must be a regular file"
        encrypt_key_file = str(kf)
    encrypt_password = (data.get("encrypt_password") or "").strip()
    if bool(data.get("encrypt", False)) and not encrypt_password and not encrypt_key_file:
        return None, ("encrypt requires encrypt_password or encrypt_key_file "
                      "(a run would otherwise silently write unencrypted output)")
    return encrypt_key_file, None


def _number(data: dict, key: str, cast, default=None):
    """data[key] converted with int or float, or ValueError naming the field.

    A value the client sent that is not a number is the client's mistake, so
    api_start answers it with a 400 (RFC 9110: 400 for a client error, 500 for
    a server fault) instead of letting the conversion crash into a 500.
    """
    try:
        return cast(data.get(key, default))
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number") from None


def _number_at_least(data: dict, key: str, cast, default, minimum):
    """Like _number, but a value below ``minimum`` is a 400 too."""
    value = _number(data, key, cast, default)
    if value < minimum:
        raise ValueError(f"{key} must be at least {minimum}")
    return value


def _crf_or_none(data: dict, key: str):
    """data[key] as a CRF the encoders accept, None when blank, else a 400."""
    if not str(data.get(key, "")).strip():
        return None
    value = _number(data, key, int)
    if not CRF_USER_MIN <= value <= CRF_USER_MAX:
        raise ValueError(f"{key} must be between {CRF_USER_MIN} and {CRF_USER_MAX}")
    return value


def _build_start_config(data: dict, camera_id: str, resolved_input, output_dir: str,
                        encrypt_key_file):
    """The pipeline config dict for a validated start request."""
    # A live camera/stream defaults to 10 min segments, a file to 60 s. Only
    # when the caller omits segment_seconds; an explicit value always wins.
    _is_live_input = isinstance(resolved_input, int) or (
        isinstance(resolved_input, str) and bool(_LIVE_URL_RE.match(resolved_input))
    )
    _default_segment_seconds = 600 if _is_live_input else 60

    config = {
        "input_source": resolved_input,
        "camera_id": camera_id,
        "output_dir": output_dir,
        "segment_seconds": data.get("segment_seconds", _default_segment_seconds),
        "bg_method": data.get("bg_method", "MOG2"),
        "warmup_frames": data.get("warmup_frames", 120),
        "detector_size": data.get("detector_size"),
        "mode": data.get("mode", "mode0"),
        "enhance": bool(data.get("enhance", False)),
        "enhance_model": data.get("enhance_model", "bicubic"),
        "enhance_scale": data.get("enhance_scale", 4),
        "enhance_every_n": _number_at_least(data, "enhance_every_n", int, 1, 1),
        "enhance_max_roi_px": _number(data, "enhance_max_roi_px", int, 200),
        "enhance_device": data.get("enhance_device", "auto"),
        "upscale_output": bool(data.get("upscale_output", False)),
        "encrypt": bool(data.get("encrypt", False)),
        "encrypt_password": data.get("encrypt_password", ""),
        "encrypt_key_file": encrypt_key_file,
        "object_filter": bool(data.get("object_filter", True)),
        "use_pose_classification": bool(data.get("use_pose_classification", False)),
        # One switch for boxes, mode name and time on the saved video.
        "overlays": bool(data.get("overlays", False)),
        "filter_confidence": _number(data, "filter_confidence", float, 0.30),
        # Codec: "auto" (default; libx264 for mode0/mode1, libsvtav1 for
        # mode2/mode3 via config.default_codec_for_mode), "libsvtav1",
        # "libaom-av1" (slower reference AV1) or "libx264". H.265/HEVC is not
        # offered (patent licensing). ROIEncoder falls back to libx264 if the
        # chosen encoder is missing from the ffmpeg build.
        # Author: Bloodawn (KheivenD), 2026-05-03.
        "codec": str(data.get("codec", "auto") or "auto").strip(),
        # Foreground CRF. None means the mode default (18 for Mode 0/1/2, 38
        # for Mode 3). Lower = better quality, larger file.
        # Author: Bloodawn (KheivenD), 2026-05-02 (Mode 3 redo).
        "crf": _crf_or_none(data, "crf"),
        # background_crf drives the dual-CRF background stream (None keeps the
        # encoder default); preset names the surveillance preset the config
        # came from (informational).
        "background_crf": _crf_or_none(data, "background_crf"),
        "preset": (str(data.get("preset")).strip() or None) if data.get("preset") else None,
        "verbose": bool(data.get("verbose", False)),
        # Storage cap (capped CRF), 0 = uncapped.
        "max_bitrate_kbps": _clamp_int(data.get("max_bitrate_kbps"), 0, 0, 200000),
        # Pre-encode denoiser for night/IR footage: "auto" (default, night footage only), "", "hqdn3d", "atadenoise"
        # (the encoder drops anything else).
        "denoise": (str(data.get("denoise")).strip().lower()
                    if data.get("denoise") is not None else "auto"),
        # Encoder-level ROI (x264/x265 only), opt-in.
        "roi_qp": bool(data.get("roi_qp", False)),
        # Keyframe interval in seconds (long GOP for static cameras); 0 keeps
        # the FFmpeg default.
        "gop_seconds": _clamp_int(data.get("gop_seconds"), 20, 0, 600),
        # VMAF-targeted rate control: None keeps the fixed-CRF path, a value
        # is clamped into the supported band (docs/RESEARCH-VMAF-TARGET.md).
        "target_vmaf": _clamp_float_or_none(
            data.get("target_vmaf"), _TARGET_VMAF_MIN, _TARGET_VMAF_MAX),
    }
    return config


def _resolve_output_dir(data: dict):
    """(output_dir, None), or (None, error text).

    The folder chosen in Setup is the default, never an implicit cloud folder
    (see _default_output_dir). A device token's own choice is confined.
    """
    raw_out = str(data.get("output_dir") or "").strip()
    try:
        if raw_out:
            raw_out = _confine_for_device_token(raw_out)
        return str(_safe_output_dir(raw_out or _default_output_dir())), None
    except ValueError as exc:
        return None, f"output_dir {_OUTSIDE_MEDIA_ROOTS}" if raw_out else str(exc)


def _start_worker(worker) -> bool:
    """Start the claimed job thread; free the slot if it cannot start."""
    try:
        worker.start()
    except RuntimeError as exc:
        log.error("Could not start the pipeline thread: %s", exc)
        with _state_lock:
            _status["running"] = False
            _status["error"] = "could not start the pipeline thread"
        return False
    return True


_CODEC_CHOICES = ("libx264", "libx265", "libsvtav1", "libaom-av1",
                  "h264_nvenc", "hevc_nvenc", "av1_nvenc")


@pipeline_bp.route("/api/codecs")
def api_codecs():
    """Which codecs this machine can really encode with, and what "auto" means.

    A GPU codec is only "usable" after a tiny test encode succeeds, so a PC
    without the card says so before a job quietly falls back to H.264.
    """
    return jsonify({
        "usable": {name: _ffmpeg_encoder_usable(name) for name in _CODEC_CHOICES},
        "auto": {m: default_codec_for_mode(m) for m in ("mode0", "mode1", "mode2", "mode3")},
        "crf_min": CRF_USER_MIN,
        "crf_max": CRF_USER_MAX,
    })


@pipeline_bp.route("/api/start", methods=["POST"])
@idempotent
def api_start():
    # _pipeline_thread / _stop_event live in pipeline_runner; assign through
    # that module so the forwarder and /api/stop see them.
    with _state_lock:
        if _status["running"]:
            return jsonify({"error": "Pipeline already running"}), 409

    data = request.get_json(force=True) or {}

    camera_id = str(data.get("camera_id", "cam_00")).strip()
    if not _CAMERA_ID_RE.match(camera_id):
        return jsonify({"error": "camera_id must be 1-64 alphanumeric/dash/underscore chars"}), 400

    resolved_input, input_error = _parse_input_source(data)
    if input_error:
        return jsonify({"error": input_error}), 400

    # Default output dir: the folder chosen in Setup, else a local default;
    # never an implicit cloud folder (see _default_output_dir).
    # Author: Bloodawn (KheivenD), 2026-05-02.
    output_dir, out_error = _resolve_output_dir(data)
    if out_error:
        return jsonify({"error": out_error}), 400

    encrypt_key_file, encrypt_error = _validate_encrypt_inputs(data)
    if encrypt_error:
        return jsonify({"error": encrypt_error}), 400

    try:
        config = _build_start_config(data, camera_id, resolved_input, output_dir, encrypt_key_file)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    # A job id clients can correlate across /api/status and /api/jobs/recent.
    config["job_id"] = _uuid.uuid4().hex[:12]

    # Claim the single job slot atomically. The early check is only a fast
    # fail: two near-simultaneous POSTs (a phone retrying) can both pass it, so
    # the re-check and the claim happen under one lock.
    # Author: Bloodawn (KheivenD), 2026-08-16 (M4 job registry + TOCTOU).
    new_stop = threading.Event()
    worker = threading.Thread(
        target=_run_pipeline_thread,
        args=(config, new_stop),
        daemon=True,
        name="pipeline-worker",
    )
    with _state_lock:
        if _status["running"] or (
            _pipeline_runner._pipeline_thread is not None
            and _pipeline_runner._pipeline_thread.is_alive()
        ):
            return jsonify({"error": "Pipeline already running"}), 409
        _status["running"] = True          # claim the single job slot
        _status["error"] = None
        _status["job_id"] = config["job_id"]
        _status["last_config"] = config
        _pipeline_runner._stop_event = new_stop
        _pipeline_runner._pipeline_thread = worker
    if not _start_worker(worker):
        return jsonify({"error": "could not start the pipeline thread"}), 500

    return jsonify({"ok": True, "job_id": config["job_id"], "config": _public_config(config)})


@pipeline_bp.route("/api/stop", methods=["POST"])
def api_stop():
    # _stop_event / _active_encoder live in pipeline_runner; read them through
    # that module so the forwarder stays consistent.
    with _state_lock:
        if not _status["running"]:
            return jsonify({"error": "Pipeline not running"}), 409

    if _pipeline_runner._stop_event:
        _pipeline_runner._stop_event.set()
        log.info("Stop signal sent to pipeline.")

    # A thread blocked in finish_segment() waiting for FFmpeg needs the pipe
    # aborted so it can exit.
    #
    # A camera or stream is different from a file: the segment being written
    # is footage that cannot be recorded again, so STOP lets the pipeline save
    # it (a few seconds) instead of killing FFmpeg. If that has not finished
    # in _LIVE_STOP_GRACE_SECONDS the pipe is aborted as before, so a stuck
    # encoder can never make STOP hang.
    enc = _pipeline_runner._active_encoder
    if enc is not None:
        with _state_lock:
            src = (_status.get("last_config") or {}).get("input_source")
        live = isinstance(src, int) or (
            isinstance(src, str) and bool(_LIVE_URL_RE.match(src)))
        if live:
            def _abort_if_still_running(_enc=enc):
                with _state_lock:
                    still = _status["running"]
                if still:
                    try:
                        _enc.abort_segment()
                        log.warning("Live stop: saving took over %ds, FFmpeg pipe aborted.",
                                    _LIVE_STOP_GRACE_SECONDS)
                    except Exception as exc:  # noqa: BLE001
                        log.debug("abort_segment failed: %s", exc)
            _t = threading.Timer(_LIVE_STOP_GRACE_SECONDS, _abort_if_still_running)
            _t.daemon = True
            _t.start()
        else:
            try:
                enc.abort_segment()
                log.info("Active FFmpeg pipe aborted.")
            except Exception as exc:  # noqa: BLE001 - best effort; the stop event is already set
                log.debug("abort_segment failed: %s", exc)

    return jsonify({"ok": True})
