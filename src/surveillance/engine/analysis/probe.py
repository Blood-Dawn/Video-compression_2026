"""
Stream facts and per-frame records read with ffprobe.

Frame type and coded size per frame are what bitrate and GOP analyzers are
built on. Nothing here decodes pixels in Python.
Author: Bloodawn (KheivenD), 2026-12-30 (advanced metrics).
"""

import json
import subprocess
from pathlib import Path

from surveillance.media.ffmpeg import LOCAL_INPUT_PROTOCOLS, ffprobe_path

# ffprobe on a long file decodes every frame; this is the ceiling, not the norm.
_TIMEOUT_S = 1800


def _run(args: list, path: Path) -> str:
    cmd = [ffprobe_path(), *LOCAL_INPUT_PROTOCOLS, "-v", "error", *args, str(path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=_TIMEOUT_S,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise ValueError("ffprobe could not read this file")
    return proc.stdout


def _number(value, cast=float):
    try:
        return cast(value)
    except (TypeError, ValueError):
        return None


def rate(value: str) -> "float | None":
    """ffprobe frame rates come as "30000/1001"."""
    num, _, den = str(value or "").partition("/")
    n, d = _number(num), _number(den or 1)
    return round(n / d, 3) if n and d else None


def _bit_depth(video: dict) -> int:
    declared = _number(video.get("bits_per_raw_sample"), int)
    if declared:
        return declared
    pix = str(video.get("pix_fmt", ""))
    return next((d for d in (12, 10) if f"p{d}" in pix), 8)


def stream_info(path: Path) -> dict:
    """Container, video and audio facts. Raises ValueError without a video stream."""
    data = json.loads(_run(["-print_format", "json", "-show_format", "-show_streams"], path))
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise ValueError("this file has no video stream")
    fmt = data.get("format", {})
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    return {
        "file_name": path.name,
        "size_bytes": path.stat().st_size,
        "container": fmt.get("format_long_name") or fmt.get("format_name"),
        "duration_s": _number(fmt.get("duration")) or _number(video.get("duration")),
        "overall_bitrate": _number(fmt.get("bit_rate"), int),
        "codec": video.get("codec_name"),
        "profile": video.get("profile"),
        "level": video.get("level"),
        "width": video.get("width"),
        "height": video.get("height"),
        "fps": rate(video.get("avg_frame_rate")),
        "nominal_fps": rate(video.get("r_frame_rate")),
        "pix_fmt": video.get("pix_fmt"),
        "bit_depth": _bit_depth(video),
        "color_space": video.get("color_space"),
        "color_primaries": video.get("color_primaries"),
        "color_transfer": video.get("color_transfer"),
        "color_range": video.get("color_range"),
        "field_order": video.get("field_order"),
        "b_frames_max": video.get("has_b_frames"),
        "reference_frames": video.get("refs"),
        "encoder_tag": tags.get("encoder"),
        "comment": tags.get("comment"),
        "created": tags.get("creation_time"),
        "audio": [{"codec": s.get("codec_name"), "channels": s.get("channels"),
                   "sample_rate": _number(s.get("sample_rate"), int),
                   "bitrate": _number(s.get("bit_rate"), int)}
                  for s in streams if s.get("codec_type") == "audio"],
    }


def frames(path: Path) -> list:
    """[{"t": seconds, "bytes": coded size, "type": "I"|"P"|"B"|"?", "key": bool}]"""
    out = _run(["-select_streams", "v:0", "-print_format", "json", "-show_entries",
                "frame=key_frame,pict_type,pkt_size,best_effort_timestamp_time"], path)
    rows = []
    for f in json.loads(out).get("frames", []):
        t = _number(f.get("best_effort_timestamp_time"))
        rows.append({
            "t": t if t is not None else (rows[-1]["t"] if rows else 0.0),
            "bytes": _number(f.get("pkt_size"), int) or 0,
            "type": f.get("pict_type") or "?",
            "key": bool(f.get("key_frame")),
        })
    start = rows[0]["t"] if rows else 0.0
    for row in rows:
        row["t"] = round(row["t"] - start, 4)
    return rows
