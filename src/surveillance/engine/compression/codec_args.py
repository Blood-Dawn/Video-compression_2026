"""
FFmpeg output arguments for each codec: quality, GOP and rate cap.

Pure functions of their inputs, so tests can assert the exact arguments
without running an encode (R4 Phase 2, docs/RESEARCH-COMPRESSION.md).

One reason to change: how a codec is driven.
"""

from surveillance.engine import gpu_use


# NVENC speed presets are p1 (fastest) .. p7 (best); map the x264-style
# preset names the rest of the app uses onto that scale.
_NVENC_PRESETS = {
    "ultrafast": "p1", "superfast": "p2", "veryfast": "p3",
    "faster": "p4", "fast": "p4", "medium": "p5",
    "slow": "p6", "slower": "p7", "veryslow": "p7",
}

# Stands for "no cap" on NVENC, which needs an explicit rate to mean it.
_NVENC_NO_CAP_KBPS = 300_000


def output_kwargs(crf: int, fps: float, *, codec, gop_seconds, max_bitrate_kbps,
                  preset: str) -> dict:
    """FFmpeg output kwargs for one segment: codec, quality, long GOP,
    optional capped-CRF rate bound."""
    codec = (codec or "libx264").lower()
    safe_fps = fps if fps and fps > 0 else 30.0
    gop = int(round(gop_seconds * safe_fps)) if gop_seconds else 0
    kbps = max_bitrate_kbps
    kw: dict = {"vcodec": codec, "pix_fmt": "yuv420p"}
    if codec in ("libaom-av1", "av1"):
        kw.update(_av1_aom_kwargs(crf, gop))
    elif codec == "libsvtav1":
        kw.update(_svtav1_kwargs(crf, gop, kbps))
    elif codec in ("h264_nvenc", "hevc_nvenc", "av1_nvenc"):
        kw.update(_nvenc_kwargs(crf, gop, kbps, preset))
        gpu_use.note(gpu_use.ENCODING)
    else:  # libx264 / libx265
        kw.update(_x26x_kwargs(crf, gop, kbps, preset))
    return kw


def _av1_aom_kwargs(crf: int, gop: int) -> dict:
    kw: dict = {"crf": crf, "cpu-used": 8, "row-mt": 1}   # fastest, threaded rows
    if gop:
        kw["g"] = gop
    return kw


def _svtav1_kwargs(crf: int, gop: int, kbps) -> dict:
    kw: dict = {"crf": crf, "preset": 10}
    params = []
    if gop:
        params.append(f"keyint={gop}")
    if kbps:
        # SVT-AV1's capped CRF: soft max bitrate in kbps (CRF-only).
        params.append(f"mbr={kbps}")
    if params:
        kw["svtav1-params"] = ":".join(params)
    return kw


def _nvenc_kwargs(crf: int, gop: int, kbps, preset: str) -> dict:
    # Constant-quality VBR: the NVENC analogue of CRF. b:v 0 lets CQ
    # drive the rate; av1_nvenc's CQ scale (0-63) got the same +5
    # translation as the software AV1 encoders in __init__.
    kw: dict = {"rc": "vbr", "cq": crf, "b:v": "0",
                "preset": _NVENC_PRESETS.get(preset, "p4")}
    if gop:
        kw["g"] = gop
    # With no cap NVENC still applies a low ceiling of its own, so every
    # quality number below about 20 gave the same file. Lift it.
    ceiling = kbps or _NVENC_NO_CAP_KBPS
    kw["maxrate"] = f"{ceiling}k"
    kw["bufsize"] = f"{2 * ceiling}k"
    return kw


def _x26x_kwargs(crf: int, gop: int, kbps, preset: str) -> dict:
    kw: dict = {"crf": crf, "preset": preset}
    if gop:
        kw["g"] = gop
    if kbps:
        # Classic capped CRF: CRF quality target bounded by VBV.
        kw["maxrate"] = f"{kbps}k"
        kw["bufsize"] = f"{2 * kbps}k"
    return kw
