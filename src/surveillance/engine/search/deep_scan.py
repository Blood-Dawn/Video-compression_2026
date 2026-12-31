"""
Go through one video twice a second and list every car, person and pet in it.
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Iterator

import cv2
import numpy as np

from surveillance.engine.search import changes
from surveillance.engine.search.tracks import Track, Tracker, iou
from surveillance.media.ffmpeg import LOCAL_INPUT_PROTOCOLS, ffmpeg_path

SAMPLE_SECONDS = 0.5
_WIDTH = 1920


def read_ppm(stream) -> np.ndarray | None:
    """The next picture of an FFmpeg ``image2pipe`` PPM stream, or None at the end."""
    if not stream.readline().startswith(b"P6"):
        return None
    width, height = (int(v) for v in stream.readline().split())
    stream.readline()                       # maximum value, always 255
    data = stream.read(width * height * 3)
    if len(data) < width * height * 3:
        return None
    rgb = np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def stream_frames(path: Path, every: float = SAMPLE_SECONDS) -> Iterator[tuple[float, np.ndarray]]:
    """(seconds, BGR frame) every ``every`` seconds, one at a time (AV1 included).

    Raises ValueError when FFmpeg cannot read the file at all.
    """
    cmd = [ffmpeg_path(), "-v", "error", "-nostdin", *LOCAL_INPUT_PROTOCOLS, "-i", str(path),
           "-vf", f"fps=1/{every}:round=up,scale='min({_WIDTH},iw)':-2,format=rgb24",
           "-f", "image2pipe", "-c:v", "ppm", "-"]
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errors) as process:
            count = 0
            try:
                while (frame := read_ppm(process.stdout)) is not None:
                    yield count * every, frame
                    count += 1
            finally:
                process.kill()
        if not count:
            errors.seek(0)
            raise ValueError(errors.read().decode(errors="replace")[-300:] or "no video frames")


def scan(path: Path, detector, progress: Callable[[float], None] = lambda s: None) -> list[Track]:
    """Every appearance in the video. ``progress`` gets the seconds done."""
    tracker = Tracker()
    previous, found, reused = None, [], 0
    # A detector that can, also skips the unchanged pieces of a changed picture.
    look = detector.for_video() if hasattr(detector, "for_video") else detector.infer
    for seconds, frame in stream_frames(path):
        thumb = changes.thumbnail(frame)
        # A scene that has not changed holds the same things; skip the model.
        if reused >= changes.RECHECK or changes.moved(thumb, previous):
            found, previous, reused = look(frame), thumb, 0
        else:
            reused += 1
        tracker.update(seconds, found, frame)
        progress(seconds)
    return tracker.results()


_SAME_PLACE = 0.5       # overlap above which the video already shows this object


def _fractions(box, width: int, height: int) -> tuple[float, float, float, float]:
    return box[0] / width, box[1] / height, box[2] / width, box[3] / height


def only_in_picture(picture: np.ndarray, detector, tracks: list[Track],
                    duration: float) -> list[Track]:
    """Things in the clip's still picture that the video scan did not list."""
    height, width = picture.shape[:2]
    seen = [(v.box[0], v.box[1], v.box[0] + v.box[2], v.box[1] + v.box[3])
            for t in tracks if not t.moved for v in t.views]
    tracker = Tracker()
    tracker.update(0.0, detector.infer(picture), picture)
    missing = [t for t in tracker.tracks
               if not any(iou(_fractions(t.box, width, height), box) > _SAME_PLACE for box in seen)]
    for track in missing:
        track.last = duration
        # Nothing ever moved it, so its one box holds to the end.
        end = round(max(duration - SAMPLE_SECONDS, 0.0), 2)
        track.path = [track.path[0], (end, *track.path[0][1:])]
    return missing
