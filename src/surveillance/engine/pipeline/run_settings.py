"""Turning the options of a run into the settings the encoder gets.

One reason to change: a default or a choice rule.
"""

import logging
import os
from pathlib import Path
import cv2
import numpy as np

from surveillance.config import default_codec_for_mode


log = logging.getLogger("surveillance.engine.pipeline.pipeline")


def _time_of_day_from_mean(avg: float) -> str:
    if avg >= 110:
        return "day"
    if avg >= 40:
        return "dusk_dawn"
    return "night"


def _time_of_day_from_brightness(samples: list) -> str:
    """Classify time of day from the segment's own footage, not the clock.

    ``samples`` are per-frame mean brightness values (0-255, averaged over
    B/G/R). Thresholds: outdoor daylight >= 110, dusk, dawn, indoor or
    overcast light 40-109, low light or night < 40. The wall clock cannot be
    used because a daytime clip compressed at 2am would be tagged "night".

    Returns "unknown" when no frames were sampled rather than guessing.
    """
    if not samples:
        return "unknown"
    return _time_of_day_from_mean(sum(samples) / len(samples))


def _mean_brightness(frame: np.ndarray) -> float:
    """Mean of every pixel value in the frame, same as float(frame.mean())."""
    # cv2.mean is about 4x faster than ndarray.mean on a full frame. Every
    # channel has the same pixel count, so the mean of the channel means is
    # the mean of the whole array.
    channels = frame.shape[2] if frame.ndim == 3 else 1
    return sum(cv2.mean(frame)[:channels]) / channels


def _source_bitrate_kbps(input_source, total_frames: int, fps: float) -> int:
    """Average bitrate of a source file in kbps, or 0 when it cannot be measured."""
    try:
        path = Path(str(input_source))
        if not (path.is_file() and total_frames > 0 and fps > 0):
            return 0
        size = path.stat().st_size
    except (OSError, ValueError):
        return 0
    duration_s = total_frames / fps
    if duration_s <= 0 or size <= 0:
        return 0
    return int(size * 8 / 1000 / duration_s)

# Must match ROIEncoder's H.264 to AV1 CRF translation.
_AV1_CRF_CODECS = {"libaom-av1", "libsvtav1", "av1", "av1_nvenc"}

_AV1_CRF_OFFSET = 5


def _is_stream_source(input_source) -> bool:
    """True for a camera index or a network URL, which cannot be probed or re-read."""
    return isinstance(input_source, int) or "://" in str(input_source)


def _apply_vmaf_target(input_source, codec, resolved_crf: int, target_vmaf,
                       encode_preset: str) -> int:
    """VMAF-targeted rate control (R5 TASK 5.1). Opt-in.

    When target_vmaf is set and the source is a FILE, sample-encode a few short
    segments to find the largest CRF (smallest file) that still clears the
    perceptual target, and return that instead of the fixed CRF. The search
    never raises and never hangs: any failure (no libvmaf, live source, no
    convergence) returns resolved_crf unchanged and logs the reason.
    Design: docs/RESEARCH-VMAF-TARGET.md.
    """
    if target_vmaf is None or _is_stream_source(input_source):
        return resolved_crf
    from surveillance.engine.compression.vmaf_target import find_crf_for_target
    _tv = find_crf_for_target(
        input_source, codec=codec, fixed_crf=resolved_crf,
        target_vmaf=target_vmaf, preset=encode_preset,
    )
    if _tv.used_target:
        log.info("VMAF target %.1f: CRF %d -> %d (measured VMAF %.2f, "
                 "%d probe(s)%s)", _tv.target_vmaf, resolved_crf, _tv.crf,
                 _tv.measured_vmaf if _tv.measured_vmaf is not None else -1.0,
                 _tv.probes, ", cached" if _tv.cached else "")
        # The search ran on the codec's own CRF scale, but ROIEncoder treats
        # its CRF as H.264-style and adds 5 for AV1. Undo that here so the
        # encode uses exactly the CRF that met the target.
        if (codec or "").lower() in _AV1_CRF_CODECS:
            return max(0, _tv.crf - _AV1_CRF_OFFSET)
        return _tv.crf
    log.info("VMAF target requested but not used (%s); keeping fixed CRF %d.",
             _tv.fallback_reason, resolved_crf)
    return resolved_crf


def _resolve_max_bitrate_kbps(mode: str, max_bitrate_kbps, input_source,
                              total_frames: int, fps: float):
    """Auto safety cap on the output bitrate.

    On hard or noisy footage, or with the ultrafast preset of modes 2 and 3,
    CRF encoding can land above the source's own bitrate and produce a
    "compressed" file bigger than the original. Without an explicit
    --max-bitrate-kbps, cap at the source file's average bitrate. Skipped for
    live sources (no file to measure) and when the caller gave a cap (theirs wins, even above
    the source rate). Mode 0 is capped too: a corpus run saw a Mode 0 file
    twice the size of its source. Returns the value to hand the encoder.
    """
    if max_bitrate_kbps:
        return max_bitrate_kbps
    auto_cap_kbps = _source_bitrate_kbps(input_source, total_frames, fps)
    if auto_cap_kbps > 0:
        log.info(
            "No max-bitrate-kbps given: capping at the source file's own "
            "~%d kbps so compression can't make the file bigger.",
            auto_cap_kbps,
        )
        return auto_cap_kbps
    return max_bitrate_kbps


def _resolve_foreground_crf(mode: str, crf) -> int:
    """Foreground CRF: an explicit value wins, otherwise a per-mode default.

    Modes get progressively more aggressive foreground CRF from mode0 to mode3
    so each mode compresses harder than the last: mode0 uses 26 (regular
    everyday compression, every frame kept), mode1 uses 18 (event clips stay
    near lossless), mode2 uses 23, mode3 uses 38 (its blacked-out background takes near-zero
    bits, so the ROI pixels get compressed hardest).
    """
    if crf is not None:
        return int(crf)
    if mode == "mode3":
        return 38
    if mode == "mode2":
        return 23
    if mode == "mode0":
        return 26
    return 18


def _resolve_codec(mode: str, codec):
    """Codec: an explicit value wins, None or "auto" or "" picks the per-mode
    default (H.264 for mode0 and mode1, AV1 for mode2 and mode3). ROIEncoder
    still falls back if the running FFmpeg lacks the chosen encoder."""
    if codec is None or str(codec).strip().lower() in ("", "auto"):
        return default_codec_for_mode(mode)
    return codec


def _resolve_background_crf(background_crf) -> int:
    """Background CRF for the dual-CRF stream; 40 unless the caller set one."""
    return int(background_crf) if background_crf is not None else 40

NIGHT_LUMA_THRESHOLD = 60.0


def _resolve_denoise(denoise, mode: str, input_source) -> str:
    """Turn denoise="auto" into "hqdn3d" for night or infrared footage, else off.

    Night grain costs a lot of bits on areas that never change. A light
    spatial plus temporal denoise before encoding removes most of that without
    touching daytime footage. Mode 0 keeps every pixel as recorded, so it is
    never denoised automatically. Live sources and unreadable files stay off.
    An explicit "", "hqdn3d" or "atadenoise" always wins.
    """
    wanted = (denoise or "").strip().lower()
    if wanted != "auto":
        return wanted
    if (mode == "mode0" or _is_stream_source(input_source)
            or not isinstance(input_source, (str, os.PathLike))):
        return ""
    try:
        cap = cv2.VideoCapture(str(input_source))
        try:
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if not cap.isOpened() or total < 10:
                return ""
            lumas = []
            for frac in (0.1, 0.3, 0.5, 0.7, 0.9):
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * frac))
                ok, frame = cap.read()
                if ok and frame is not None:
                    lumas.append(float(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).mean()))
        finally:
            cap.release()
    except Exception:  # noqa: BLE001 - probing must never break a compression run
        return ""
    if lumas and (sum(lumas) / len(lumas)) < NIGHT_LUMA_THRESHOLD:
        log.info("Night footage detected (mean luma %.0f): denoising with hqdn3d.",
                 sum(lumas) / len(lumas))
        return "hqdn3d"
    return ""
