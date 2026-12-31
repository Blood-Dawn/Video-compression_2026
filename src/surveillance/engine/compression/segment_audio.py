"""
Audio for an encoded segment: detecting it and putting it back.

One reason to change: how audio is carried over from the source.
"""

import logging
import subprocess
from pathlib import Path

from surveillance.media.ffmpeg import ffmpeg_path, ffprobe_path, LOCAL_INPUT_PROTOCOLS


log = logging.getLogger("surveillance.engine.compression.roi_encoder")


def probe_has_audio(path: str) -> bool:
    """Return True if the file has at least one audio stream."""
    try:
        out = subprocess.run(
            [ffprobe_path(), *LOCAL_INPUT_PROTOCOLS, "-v", "error",
             "-select_streams", "a", "-show_entries", "stream=index",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=30, check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("Audio probe failed for %s, output will have no audio: %s", path, exc)
        return False
    return bool(out.stdout.strip())


def mux_audio(video_path: Path, source_path: str, start_s: float, has_audio) -> None:
    """Re-attach source_path's audio to the video-only video_path, in place.

    The frame pipe carries video only. ``has_audio`` is called only for file
    sources. AAC 128k because browsers play it inline without extra codecs.
    On any failure the video-only output is kept.
    """
    if "://" in str(source_path):
        # A live URL (RTSP, HTTP, RTMP) cannot be reopened later and seeked
        # to a past moment: the new connection starts at "now", so the
        # audio would be from the wrong time or missing. Keep video only.
        log.debug("No audio muxed for %s: the source is a live stream", video_path.name)
        return

    if not has_audio():
        return  # Source has no audio. Nothing to mux

    temp_path = video_path.with_suffix(".audio_tmp.mp4")
    try:
        mux_args = [
            ffmpeg_path(), "-y",
            *LOCAL_INPUT_PROTOCOLS, "-i", str(video_path),
            *(["-ss", f"{start_s:.3f}"] if start_s > 0 else []),
            *LOCAL_INPUT_PROTOCOLS, "-i", str(source_path),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
            "-shortest",
            str(temp_path),
        ]
        proc = subprocess.run(
            mux_args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # SEC-007: bound the mux so a crafted/corrupt input cannot hang
            # the encode worker forever. On timeout this raises
            # TimeoutExpired, caught below -> keep the video-only output.
            timeout=300,
        )
        if proc.returncode != 0:
            log.warning(
                "Audio mux failed (exit %d) for %s. Keeping video-only output.",
                proc.returncode, video_path.name,
            )
            if temp_path.exists():
                temp_path.unlink()
            return

        temp_path.replace(video_path)
        log.debug("Audio muxed into %s (AAC 128k from %s)", video_path.name, source_path)

    except Exception as exc:
        log.warning(
            "Audio mux raised %s for %s. Keeping video-only output. Error: %s",
            type(exc).__name__, video_path.name, exc,
        )
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
