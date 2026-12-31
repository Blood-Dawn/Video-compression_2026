"""
Runs the analysis stages for one file and assembles the report.

Each stage is timed and listed under "trace", so the page can say how every
number was measured and how long it took.
Author: Bloodawn (KheivenD), 2026-12-30 (advanced metrics).
"""

import subprocess
import time
from pathlib import Path
from typing import Callable

from surveillance.engine.analysis import content, probe, quality, summary
from surveillance.media.ffmpeg import ffmpeg_path

SCHEMA = 1


def _ffmpeg_version() -> str:
    proc = subprocess.run([ffmpeg_path(), "-version"], capture_output=True, text=True, timeout=30)
    words = proc.stdout.split()
    return words[2] if len(words) > 2 else "unknown"


class _Trace:
    """Runs each stage, times it and tells the caller which one is running."""

    def __init__(self, progress):
        self.progress = progress
        self.stages: list = []

    def run(self, name: str, how: str, work):
        self.progress(name, 0.0)
        began = time.perf_counter()
        result = work()
        self.stages.append({"stage": name, "how": how,
                            "seconds": round(time.perf_counter() - began, 2)})
        return result


def _timed(records: list, fps: float) -> list:
    """Raw camera streams (.h264, .dav) can carry no timestamps at all."""
    if len(records) > 1 and records[-1]["t"] <= 0:
        return [{**r, "t": round(i / fps, 4)} for i, r in enumerate(records)]
    return records


def _compare(source: Path, path: Path, info: dict, total: int, trace: _Trace) -> tuple:
    """(original's stream facts, per-frame scores, None) or (None, None, why not)."""
    original = probe.stream_info(source)
    skipped = quality.not_comparable(original, info, len(probe.frames(source)), total)
    if skipped:
        return None, None, skipped
    how = ("libvmaf: VMAF, PSNR (luma), SSIM" if quality.has_libvmaf()
           else "FFmpeg ssim and psnr filters (this FFmpeg has no libvmaf)")
    scores = trace.run("Compare with the original", how, lambda: quality.compare(source, path))
    return original, scores, None


def _add_scores(series: dict, original: dict, scores: list) -> dict:
    """Adds the score series and returns their summary."""
    times = series["t"]
    scores = scores[:len(times)]
    compared = summary.quality_summary(scores, times)
    compared["source"] = {k: original[k] for k in
                          ("file_name", "size_bytes", "codec", "overall_bitrate")}
    for name in ("vmaf", "psnr", "ssim"):
        if compared[name]:
            values = [s[name] for s in scores]
            series[name] = values + [None] * (len(times) - len(values))
    return compared


def analyze(path: Path, source: "Path | None" = None,
            progress: "Callable[[str, float], None]" = lambda stage, frac: None) -> dict:
    """The full report for ``path``; ``source`` adds the quality comparison."""
    trace = _Trace(progress)
    info = trace.run("Read stream information", "ffprobe -show_format -show_streams",
                     lambda: probe.stream_info(path))
    records = trace.run("Read every frame's type and size", "ffprobe -show_entries frame",
                        lambda: probe.frames(path))
    if not records:
        raise ValueError("no frames could be decoded from this file")
    total = len(records)

    def _tick(n):
        if n % 15 == 0:
            progress("Measure the picture", min(1.0, n / total))

    pictures = trace.run("Measure the picture", "8-bit luma, ITU-T P.910 SI and TI",
                         lambda: content.measure(path, info["width"], info["height"], _tick))
    fps = info.get("fps") or info.get("nominal_fps") or 25.0
    count = min(total, len(pictures))
    records, pictures = _timed(records, fps)[:count], pictures[:count]
    times = [r["t"] for r in records]
    series = {"t": times, "frame_kb": [round(r["bytes"] / 1024, 2) for r in records]}
    for name in ("si", "ti", "luma", "contrast", "sharpness"):
        series[name] = [round(p[name], 2) for p in pictures]

    compared = skipped = None
    if source is not None:
        original, scores, skipped = _compare(source, path, info, total, trace)
        if scores is not None:
            compared = _add_scores(series, original, scores)

    rates = summary.bitrate(records, fps)
    groups = summary.gop(records)
    events = content.events(pictures, times, fps)
    pixels = info["width"] * info["height"] * fps
    return {
        "schema": SCHEMA,
        "stream": info,
        "frames_analyzed": count,
        "bitrate": rates,
        "bits_per_pixel": round(rates["mean"] / pixels, 4) if pixels else None,
        "gop": groups,
        "picture": {name: summary.stats(series[name])
                    for name in ("si", "ti", "luma", "contrast", "sharpness")},
        # P.910 reports one SI and one TI per video: the maximum over time.
        "si": round(max(p["si"] for p in pictures), 1),
        "ti": round(max(p["ti"] for p in pictures), 1),
        "events": events,
        "quality": compared,
        "quality_skipped": skipped,
        "findings": summary.findings(info, rates, groups, events, compared),
        "trace": {"ffmpeg": _ffmpeg_version(), "stages": trace.stages},
        "series": summary.downsample(series),
        "frame_table": {"columns": [*series, "type", "key"],
                        "rows": [[*values, r["type"], int(r["key"])]
                                 for values, r in zip(zip(*series.values()), records)]},
    }
