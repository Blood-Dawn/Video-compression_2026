"""Finding and starting FFmpeg: which encoders work here, and the raw frame pipe.

One reason to change: how FFmpeg is located or probed.
"""

import logging
import subprocess

from surveillance.media.ffmpeg import ffmpeg_path


log = logging.getLogger("surveillance.engine.compression.roi_encoder")


def _ffmpeg_pipe_process(args: list) -> subprocess.Popen:
    """Spawn FFmpeg with stdin as a pipe and stdout/stderr discarded.

    ffmpeg-python's quiet=True pipes stdout and stderr too. Nothing reads them,
    so FFmpeg blocks once the OS pipe buffer fills (~65 KB on Windows) and
    process.wait() deadlocks. DEVNULL lets FFmpeg always write.
    """
    try:
        return subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except FileNotFoundError as exc:
        # A "Compact" install (installer/svcs.iss) does not bundle FFmpeg. On a
        # machine without a system FFmpeg the bare "[WinError 2]" names no
        # culprit, so say what is missing and how to fix it.
        raise RuntimeError(
            "FFmpeg was not found (looked for it bundled with this install, "
            "then on PATH). This SVCS install does not bundle FFmpeg -- "
            "either install FFmpeg and add it to PATH, or reinstall using "
            "the Full installer option, which bundles FFmpeg for you. "
            "Setup > Help > Check dependencies shows exactly what is "
            "missing."
        ) from exc

# Cached encoder availability - `_ffmpeg_has_encoder()` checks the ffmpeg
# binary on PATH for a given encoder name and caches the result. Used by
# ROIEncoder to fall back from libsvtav1 → libx264 when the running ffmpeg
# build doesn't ship libsvtav1 (Ubuntu 22.04 stock, basic Windows ffmpeg).
# Author: Bloodawn (KheivenD), 2026-05-03 (codec-default flip).
_ENCODER_CACHE: dict = {}


def _ffmpeg_has_encoder(name: str) -> bool:
    """Return True if `ffmpeg -encoders` lists the given encoder name.

    A successful listing is cached per process. A timeout or a missing binary
    returns False without caching, since a cold start of a large FFmpeg under
    antivirus can be slow and must not pin libx264 for the whole run.
    """
    name = (name or "").strip().lower()
    if not name:
        return False
    if name in _ENCODER_CACHE:
        return _ENCODER_CACHE[name]
    try:
        out = subprocess.check_output(
            [ffmpeg_path(), "-hide_banner", "-encoders"],
            stderr=subprocess.DEVNULL, timeout=30,
        ).decode(errors="replace")
    except (subprocess.SubprocessError, OSError) as exc:
        log.warning("Could not list FFmpeg encoders (%s); treating %s as unavailable", exc, name)
        return False
    # Each encoder line looks like " V..... libsvtav1            SVT-AV1 ..."
    present = any(len(f) >= 2 and f[1].lower() == name
                  for f in (line.split() for line in out.splitlines()))
    _ENCODER_CACHE[name] = present
    return present

# Hardware encoders are listed by `ffmpeg -encoders` whenever FFmpeg was BUILT
# with them, which says nothing about the machine: Ubuntu's stock ffmpeg and
# the common Windows builds list h264_nvenc on a laptop with no NVIDIA GPU at
# all. Choosing one there passes the check above and then dies mid-segment
# with a BrokenPipeError when ffmpeg cannot open the device. For these,
# "usable" means a tiny real encode succeeds.
# Author: Bloodawn (KheivenD), 2026-09-24 (cleanup sweep).
_HW_ENCODERS = {"h264_nvenc", "hevc_nvenc", "av1_nvenc"}

_USABLE_CACHE: dict = {}


def _ffmpeg_encoder_usable(name: str) -> bool:
    """True if this machine can actually encode with ``name``.

    Software encoders only need to be listed. Hardware encoders must also
    open and encode a few frames of a synthetic source, since being compiled
    into FFmpeg does not mean the GPU and driver are present. Cached per
    process; any error counts as unusable, which routes to libx264.
    """
    name = (name or "").strip().lower()
    if not _ffmpeg_has_encoder(name):
        return False
    if name not in _HW_ENCODERS:
        return True
    if name in _USABLE_CACHE:
        return _USABLE_CACHE[name]
    try:
        proc = subprocess.run(
            [ffmpeg_path(), "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "color=c=black:size=256x256:rate=10:duration=0.3",
             "-c:v", name, "-f", "null", "-"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20,
        )
        usable = proc.returncode == 0
    except Exception:
        usable = False
    _USABLE_CACHE[name] = usable
    return usable
