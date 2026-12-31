"""
Per-frame picture measurements from one decode pass.

FFmpeg decodes to 8-bit full-range luma and NumPy/OpenCV measure it. SI and TI
follow ITU-T P.910: the spread of the Sobel-filtered frame, and the spread of
the difference from the previous frame. (FFmpeg has a siti filter, but on
1080p it ran about 40 times slower than decoding.)
Author: Bloodawn (KheivenD), 2026-12-30 (advanced metrics).
"""

import subprocess
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from surveillance.media.ffmpeg import LOCAL_INPUT_PROTOCOLS, ffmpeg_path


def measure_frame(luma: np.ndarray, previous: "np.ndarray | None") -> dict:
    """SI, TI, brightness, contrast and sharpness of one grayscale frame."""
    gx = cv2.Sobel(luma, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(luma, cv2.CV_32F, 0, 1, ksize=3)
    # P.910 leaves the outermost pixels out: the filter has no neighbours there.
    edges = cv2.magnitude(gx, gy)[1:-1, 1:-1]
    mean, std = cv2.meanStdDev(luma)
    ti = diff = 0.0
    if previous is not None:
        delta = cv2.subtract(luma, previous, dtype=cv2.CV_16S)
        ti = float(cv2.meanStdDev(delta)[1][0, 0])
        diff = float(np.abs(delta).mean())
    return {
        "si": float(cv2.meanStdDev(edges)[1][0, 0]),
        "ti": ti,
        "diff": diff,
        "luma": float(mean[0, 0]),
        "contrast": float(std[0, 0]),
        "sharpness": float(cv2.meanStdDev(cv2.Laplacian(luma, cv2.CV_32F))[1][0, 0] ** 2),
    }


def measure(path: Path, width: int, height: int,
            on_frame: "Callable[[int], None] | None" = None) -> list:
    """One dict per decoded frame. ``on_frame(n)`` reports progress and may raise."""
    cmd = [ffmpeg_path(), "-hide_banner", "-nostdin", "-v", "error", "-noautorotate",
           *LOCAL_INPUT_PROTOCOLS, "-i", str(path), "-map", "0:v:0",
           "-fps_mode", "passthrough", "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size = width * height
    rows: list = []
    previous = None
    try:
        while True:
            raw = proc.stdout.read(size)
            if len(raw) < size:
                break
            luma = np.frombuffer(raw, np.uint8).reshape(height, width)
            rows.append(measure_frame(luma, previous))
            previous = luma
            if on_frame:
                on_frame(len(rows))
    finally:
        proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
    return rows


def _runs(flags: list, times: list, min_s: float, frame_s: float) -> list:
    """[start, end] of every stretch of true flags lasting at least ``min_s``."""
    found, start = [], None
    for i, flag in enumerate([*flags, False]):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            begin, end = times[start], times[i - 1] + frame_s
            if end - begin >= min_s:
                found.append([round(begin, 2), round(end, 2)])
            start = None
    return found


def events(rows: list, times: list, fps: float) -> dict:
    """Black stretches, frozen stretches and scene cuts."""
    frame_s = 1.0 / fps if fps else 0.04
    black = [r["luma"] < 20 and r["contrast"] < 10 for r in rows]
    # The first frame has nothing to differ from, so it cannot start a freeze.
    frozen = [i > 0 and r["diff"] < 0.1 for i, r in enumerate(rows)]
    cuts = []
    for i in range(1, len(rows)):
        around = [r["diff"] for r in rows[max(1, i - 10):i]] or [0.0]
        # A cut is a jump well above both a fixed floor and the recent motion.
        if rows[i]["diff"] > 30 and rows[i]["diff"] > 3 * (sum(around) / len(around)):
            cuts.append(round(times[i], 2))
    return {
        "black": _runs(black, times, 0.5, frame_s),
        "frozen": _runs(frozen, times, 2.0, frame_s),
        "scene_cuts": cuts,
    }
