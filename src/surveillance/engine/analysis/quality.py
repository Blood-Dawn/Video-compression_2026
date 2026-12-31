"""
Picture quality of a compressed file against the video it was made from.

VMAF, PSNR and SSIM per frame from one libvmaf run. A build of FFmpeg without
libvmaf gives SSIM and PSNR from FFmpeg's own filters instead.
Author: Bloodawn (KheivenD), 2026-12-30 (advanced metrics).
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from surveillance.media.ffmpeg import LOCAL_INPUT_PROTOCOLS, ffmpeg_path

_TIMEOUT_S = 3600


@lru_cache(maxsize=1)
def has_libvmaf() -> bool:
    proc = subprocess.run([ffmpeg_path(), "-hide_banner", "-filters"],
                          capture_output=True, text=True, timeout=30)
    return " libvmaf " in proc.stdout


def not_comparable(source: dict, output: dict, source_frames: int, output_frames: int) -> "str | None":
    """Why frame N of one file is not frame N of the other, else None."""
    if (source["width"], source["height"]) != (output["width"], output["height"]):
        return "The original has a different resolution."
    if abs(source_frames - output_frames) > 1:
        return (f"The original has {source_frames} frames and this file has {output_frames}, "
                "so their frames cannot be paired. Modes that keep only moving parts of a "
                "video, and videos split into several clips, end up like this.")
    return None


def _ffmpeg(output: Path, source: Path, graph: str, cwd: str) -> None:
    # Frames are paired by position: timestamps differ between containers.
    pair = "[0:v]settb=AVTB,setpts=N[d];[1:v]settb=AVTB,setpts=N[r];"
    cmd = [ffmpeg_path(), "-hide_banner", "-nostdin", "-v", "error",
           "-noautorotate", *LOCAL_INPUT_PROTOCOLS, "-i", str(output),
           "-noautorotate", *LOCAL_INPUT_PROTOCOLS, "-i", str(source),
           "-lavfi", pair + graph, "-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=_TIMEOUT_S, cwd=cwd,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise ValueError("FFmpeg could not compare the two files")


def _with_libvmaf(output: Path, source: Path, tmp: str) -> list:
    threads = max(1, min(8, os.cpu_count() or 1))
    # A bare file name: ':' in a Windows path would end the filter option.
    _ffmpeg(output, source,
            "[d][r]libvmaf=log_path=q.json:log_fmt=json:shortest=1:"
            f"n_threads={threads}:feature=name=psnr|name=float_ssim", tmp)
    with open(os.path.join(tmp, "q.json"), encoding="utf-8") as fh:
        data = json.load(fh)
    return [{"vmaf": f["metrics"].get("vmaf"), "psnr": f["metrics"].get("psnr_y"),
             "ssim": f["metrics"].get("float_ssim")} for f in data.get("frames", [])]


def _with_builtin(output: Path, source: Path, tmp: str) -> list:
    _ffmpeg(output, source, "[d]split[d1][d2];[r]split[r1][r2];"
                            "[d1][r1]ssim=stats_file=s.log:shortest=1;"
                            "[d2][r2]psnr=stats_file=p.log:shortest=1", tmp)
    ssim = re.findall(r"All:([\d.]+)", Path(tmp, "s.log").read_text(encoding="utf-8"))
    psnr = re.findall(r"psnr_y:([\d.]+|inf)", Path(tmp, "p.log").read_text(encoding="utf-8"))
    return [{"vmaf": None, "psnr": min(float(p), 100.0), "ssim": float(s)}
            for s, p in zip(ssim, psnr)]


def compare(source: Path, output: Path) -> list:
    """Per-frame scores. Both files must already pass ``not_comparable``."""
    tmp = tempfile.mkdtemp(prefix="svcs_quality_")
    try:
        run = _with_libvmaf if has_libvmaf() else _with_builtin
        return run(output.resolve(), source.resolve(), tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
