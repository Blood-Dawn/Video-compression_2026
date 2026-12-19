"""
H264Writer - drop-in replacement for cv2.VideoWriter that produces H.264 MP4
files playable in Chrome/Firefox/Safari without plugins.

cv2.VideoWriter with fourcc "mp4v" produces MPEG-4 Part 2, which modern
browsers refuse to play.  H.264 (AVC) in an MP4 container is the universally
supported web codec.

Usage (identical API to cv2.VideoWriter):

    writer = H264Writer(output_path, fps, width, height)
    for frame in frames:
        writer.write(frame)          # frame is a BGR numpy array
    writer.release()

Or as a context manager:

    with H264Writer(output_path, fps, width, height) as w:
        w.write(frame)
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import numpy as np

try:                                       # bundled-first ffmpeg resolution (TASK 2.3)
    from utils.ffmpeg import ffmpeg_path
except ImportError:                        # pragma: no cover - import path shim
    from src.utils.ffmpeg import ffmpeg_path


class H264Writer:
    """Write BGR frames to an H.264 MP4 via an FFmpeg stdin pipe."""

    def __init__(self, output_path: str | Path, fps: float, width: int, height: int):
        self._width = int(width)
        self._height = int(height)
        self._fps = float(fps)
        self._output_path = str(output_path)
        self._proc: subprocess.Popen | None = None
        self._opened = False

        ffmpeg = ffmpeg_path()

        cmd = [
            ffmpeg, "-y",
            # Input: raw BGR frames from stdin
            "-f", "rawvideo",
            "-vcodec", "rawvideo",
            "-pix_fmt", "bgr24",
            "-s", f"{self._width}x{self._height}",
            "-r", str(self._fps),
            "-i", "pipe:0",
            # Output: H.264 in MP4, faststart for web streaming
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "16",
            "-pix_fmt", "yuv420p",   # required: libx264 needs planar YUV
            "-movflags", "+faststart",
            self._output_path,
        ]

        # stderr goes to a temp file (a pipe nobody drains could fill and
        # stall FFmpeg), so a failure can say why instead of a bare BrokenPipe.
        self._stderr = tempfile.TemporaryFile()
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=self._stderr,
        )
        self._opened = True

    def _stderr_tail(self, limit: int = 2000) -> str:
        err = getattr(self, "_stderr", None)
        if err is None:
            return ""
        try:
            err.seek(0)
            return err.read().decode("utf-8", "replace")[-limit:].strip()
        except (OSError, ValueError):
            return ""

    # ── cv2.VideoWriter-compatible API ────────────────────────────────────────

    def isOpened(self) -> bool:
        return self._opened and self._proc is not None and self._proc.poll() is None

    def write(self, frame) -> None:
        """Write one BGR frame (numpy array, shape HxWx3)."""
        if self._proc is None or self._proc.stdin is None:
            return
        if frame.shape[0] != self._height or frame.shape[1] != self._width:
            import cv2
            frame = cv2.resize(frame, (self._width, self._height))
        # Hand the pipe the array's own buffer; tobytes() would copy the
        # whole frame first. Non-contiguous views (crops) still need a copy.
        if not frame.flags.c_contiguous:
            frame = np.ascontiguousarray(frame)
        try:
            self._proc.stdin.write(frame.data)
        except BrokenPipeError:
            self._proc.wait(timeout=5)
            raise RuntimeError(f"FFmpeg exited while writing {self._output_path}: "
                               f"{self._stderr_tail()}") from None

    def release(self) -> None:
        """Finish the file. Raises RuntimeError if FFmpeg failed or wrote nothing."""
        if self._proc is None:
            self._opened = False
            return
        proc, self._proc = self._proc, None
        self._opened = False
        if proc.stdin:
            try:
                proc.stdin.close()
            except OSError:
                pass  # ffmpeg already exited (broken pipe); the return code says why
        timed_out = False
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            # Kill it so release() never hangs forever.
            timed_out = True
            try:
                proc.kill()
                proc.wait()
            except OSError:
                pass
        tail = self._stderr_tail()
        if getattr(self, "_stderr", None) is not None:
            self._stderr.close()
            self._stderr = None
        out = Path(self._output_path)
        if timed_out or proc.returncode != 0:
            why = "timed out" if timed_out else f"exited {proc.returncode}"
            raise RuntimeError(f"FFmpeg {why} writing {out}: {tail}")
        if not out.is_file() or out.stat().st_size == 0:
            raise RuntimeError(f"FFmpeg wrote no output to {out}: {tail}")

    # ── context manager ───────────────────────────────────────────────────────

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        if exc_type is None:
            self.release()
            return
        # Already failing: finish up, but let the original error surface.
        try:
            self.release()
        except RuntimeError:
            pass
