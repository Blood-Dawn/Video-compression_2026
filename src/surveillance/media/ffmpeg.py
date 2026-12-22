"""
src/surveillance/media/ffmpeg.py

FFmpeg / FFprobe binary resolution (M2 TASK 2.3).

The app used to assume `ffmpeg` was on PATH and would simply fail if it wasn't.
For the packaged installer we vendor an LGPL FFmpeg build inside the bundle, so
resolution order is now:

    1. The bundled binary (shipped next to the frozen app / in the dev tree).
    2. A binary on PATH (shutil.which).
    3. The bare name "ffmpeg" / "ffprobe" as a last resort (lets the OS resolve
       it, preserving the old behavior and any clear error message).

This makes the installed app self-contained (no "install FFmpeg first" step)
while a dev clone still uses whatever FFmpeg is on PATH.

Search locations for the bundled binary:
  * frozen:  <_MEIPASS>/ffmpeg/bin/ and <_MEIPASS>/   (PyInstaller datas dest)
  * source:  <repo>/tools/ffmpeg/bin/ and <repo>/tools/ffmpeg/

Author: Bloodawn (KheivenD), 2026-06-03 (TASK 2.3 - bundled FFmpeg).
"""

from __future__ import annotations

import os
import shutil
import sys
from functools import lru_cache
from pathlib import Path

_IS_WINDOWS = os.name == "nt"

# Put before every "-i <local file>" and in every ffprobe call on a local file.
# A playlist or concat file renamed to .mp4 can otherwise make FFmpeg open
# network URLs or other protocols (cleanup review S17-051).
LOCAL_INPUT_PROTOCOLS = ("-protocol_whitelist", "file,pipe")

# OpenCV's bundled FFmpeg reads this for every VideoCapture. Files and the
# stream protocols cameras use stay allowed; data:, subfile:, concat:, ftp:
# and the rest are refused. A value the user already set is kept and extended.
_OPENCV_ENV = "OPENCV_FFMPEG_CAPTURE_OPTIONS"
_OPENCV_PROTOCOLS = ("protocol_whitelist;file,pipe,rtp,rtsp,rtsps,srtp,udp,tcp,tls,"
                     "http,https,httpproxy,crypto,rtmp,rtmps")


def restrict_opencv_protocols() -> None:
    current = os.environ.get(_OPENCV_ENV, "")
    if "protocol_whitelist" in current:
        return
    os.environ[_OPENCV_ENV] = f"{current}|{_OPENCV_PROTOCOLS}" if current else _OPENCV_PROTOCOLS


restrict_opencv_protocols()


def _exe(name: str) -> str:
    return name + ".exe" if _IS_WINDOWS else name


def _bundle_roots() -> list[Path]:
    """Directories that may contain a vendored ffmpeg/ffprobe, most-preferred
    first.

    In a PyInstaller build, datas land under ``sys._MEIPASS``; in a source
    checkout we look under ``<repo>/tools/ffmpeg``.
    """
    roots: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        base = Path(meipass)
        roots += [base / "ffmpeg" / "bin", base / "ffmpeg", base]
    # repo root: src/surveillance/media/ffmpeg.py -> parents[3]
    repo = Path(__file__).resolve().parents[3]
    roots += [repo / "tools" / "ffmpeg" / "bin", repo / "tools" / "ffmpeg"]
    return roots


def _resolve(tool: str) -> str:
    """Resolve a tool name ("ffmpeg" / "ffprobe") to an absolute path or bare name."""
    fname = _exe(tool)
    for root in _bundle_roots():
        cand = root / fname
        try:
            if cand.is_file():
                return str(cand)
        except OSError:
            continue
    on_path = shutil.which(tool)
    if on_path:
        return on_path
    return tool  # last resort: let the OS resolve it (old behavior)


@lru_cache(maxsize=None)
def ffmpeg_path() -> str:
    """Absolute path to a usable ffmpeg, or the bare name "ffmpeg" as a fallback."""
    return _resolve("ffmpeg")


@lru_cache(maxsize=None)
def ffprobe_path() -> str:
    """Absolute path to a usable ffprobe, or the bare name "ffprobe" as a fallback."""
    return _resolve("ffprobe")


def ffmpeg_available() -> bool:
    """True if a real ffmpeg binary was found (bundled or on PATH)."""
    return ffmpeg_path() != "ffmpeg" or shutil.which("ffmpeg") is not None


def _clear_cache() -> None:
    """Reset the memoized resolutions (used by tests that move binaries around)."""
    ffmpeg_path.cache_clear()
    ffprobe_path.cache_clear()
