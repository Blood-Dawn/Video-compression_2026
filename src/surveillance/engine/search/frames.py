"""
Picks what to show the search model from one recorded clip.

A fixed camera repeats the same scene for minutes (and Mode 2 literally
stores a clean background with patches pasted on), so only frames that
differ from the last kept one are used. The model sees
224 pixels, where a car
across a yard is a few dots, so the parts that differ from the clip's
background are also cropped out and embedded on their own. Things that never
move are part of that background, so the first frame is also cut into tiles.
When the object detector is available, each person or vehicle it finds gets a
crop too: on the traffic sample that helped retrieval more than anything else.
"""
from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from surveillance.media.ffmpeg import LOCAL_INPUT_PROTOCOLS, ffmpeg_path

SAMPLE_SECONDS = 2.0
MAX_SAMPLES = 90
_THUMB = (160, 90)
_PIXEL_STEP = 25          # levels in any colour channel before a thumbnail pixel counts as changed
_CHANGED_FRACTION = 0.004
_MIN_BOX_FRACTION = 0.001
_MAX_BOXES = 2
_MAX_OBJECTS = 8
_DECODE_TIMEOUT = 600


@dataclass
class Crop:
    """One picture to embed: when it was, and where in the frame (fractions)."""
    seconds: float
    box: tuple[float, float, float, float] | None
    image: np.ndarray


def sample_frames(path: Path, duration: float = 0.0, every: float = SAMPLE_SECONDS,
                  limit: int = MAX_SAMPLES, width: int = 1280) -> list[tuple[float, np.ndarray]]:
    """(seconds, BGR frame) every few seconds, decoded by FFmpeg (AV1 included)."""
    interval = max(every, (duration or 0.0) / limit)
    with tempfile.TemporaryDirectory(prefix="svcs-search-") as folder:
        cmd = [ffmpeg_path(), "-v", "error", "-nostdin", *LOCAL_INPUT_PROTOCOLS, "-i", str(path),
               "-vf", f"fps=1/{interval:.3f}:round=up,scale='min({width},iw)':-2",
               "-frames:v", str(limit), str(Path(folder) / "%05d.jpg")]
        subprocess.run(cmd, check=True, capture_output=True, timeout=_DECODE_TIMEOUT)
        files = sorted(Path(folder).glob("*.jpg"))
        # The last sample can fall on the very end of the clip, where there is
        # no frame to seek to later, so times stop half a second short.
        last = max(duration - 0.5, 0.0) if duration else float("inf")
        frames = [(min(i * interval, last), cv2.imread(str(f))) for i, f in enumerate(files)]
    return [(t, frame) for t, frame in frames if frame is not None]


def _thumb(frame: np.ndarray) -> np.ndarray:
    # Colour, not grey: a red car on grey tarmac can be the same brightness.
    return cv2.GaussianBlur(cv2.resize(frame, _THUMB, interpolation=cv2.INTER_AREA), (3, 3), 0)


def _differs(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Pixels where any colour channel moved by more than the step."""
    return cv2.absdiff(a, b).max(axis=2) > _PIXEL_STEP


def _changed(a: np.ndarray, b: np.ndarray) -> bool:
    changed = _differs(a, b)
    return np.count_nonzero(changed) > _CHANGED_FRACTION * changed.size


def _keep_changed(thumbs: list[np.ndarray]) -> list[int]:
    """Indexes of frames that differ from the one kept before them."""
    kept: list[int] = []
    for i, thumb in enumerate(thumbs):
        if not kept or _changed(thumbs[kept[-1]], thumb):
            kept.append(i)
    return kept


def _moving_boxes(thumb: np.ndarray, background: np.ndarray) -> list[tuple[int, int, int, int]]:
    """The largest regions that differ from the background, in thumbnail pixels."""
    mask = _differs(thumb, background).astype(np.uint8)
    mask = cv2.dilate(mask, np.ones((5, 5), np.uint8))
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    boxes = [tuple(int(v) for v in stats[i][:4]) for i in range(1, count)
             if stats[i][4] >= _MIN_BOX_FRACTION * mask.size]
    return sorted(boxes, key=lambda b: b[2] * b[3], reverse=True)[:_MAX_BOXES]


def _square_crop(frame: np.ndarray, box: tuple[int, int, int, int]) -> tuple[np.ndarray, tuple]:
    """A square around a thumbnail box with some surroundings, from the full frame."""
    height, width = frame.shape[:2]
    sx, sy = width / _THUMB[0], height / _THUMB[1]
    x, y, w, h = box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy
    side = int(min(max(w * 1.3, h * 1.3, height / 5), width, height))
    left = int(min(max(x + w / 2 - side / 2, 0), width - side))
    top = int(min(max(y + h / 2 - side / 2, 0), height - side))
    where = (left / width, top / height, side / width, side / height)
    return frame[top:top + side, left:left + side], where


def _tiles(seconds: float, frame: np.ndarray) -> list[Crop]:
    """Six overlapping tiles (3 across, 2 down) so small still objects are seen."""
    height, width = frame.shape[:2]
    w, h = int(width * 0.4), int(height * 0.6)
    crops = []
    for top in (0, height - h):
        for left in (0, (width - w) // 2, width - w):
            where = (left / width, top / height, w / width, h / height)
            crops.append(Crop(seconds, where, frame[top:top + h, left:left + w]))
    return crops


def _object_crops(seconds: float, frame: np.ndarray, detector) -> list[Crop]:
    """A padded square around each of the largest detected objects."""
    height, width = frame.shape[:2]
    found = sorted((d.xyxy for d in detector.infer(frame)),
                   key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
    crops = []
    for x1, y1, x2, y2 in found[:_MAX_OBJECTS]:
        side = max(int(min(max(x2 - x1, y2 - y1) * 1.25, width, height)), 24)
        left = int(min(max((x1 + x2 - side) / 2, 0), width - side))
        top = int(min(max((y1 + y2 - side) / 2, 0), height - side))
        where = (left / width, top / height, side / width, side / height)
        crops.append(Crop(seconds, where, frame[top:top + side, left:left + side]))
    return crops


def still_crops(picture: np.ndarray, detector=None) -> list[Crop]:
    """Pictures of a clip's still scene. Seconds -1 marks them as coming from it."""
    out = _tiles(-1.0, picture)
    if detector is not None:
        out += _object_crops(-1.0, picture, detector)
    return out


def crops_for(frames: list[tuple[float, np.ndarray]], detector=None) -> list[Crop]:
    """Every picture worth embedding from a clip's sampled frames."""
    if not frames:
        return []
    thumbs = [_thumb(frame) for _, frame in frames]
    background = np.median(np.stack(thumbs), axis=0).astype(np.uint8) if len(thumbs) >= 3 else None
    out = _tiles(*frames[0])
    for i in _keep_changed(thumbs):
        seconds, frame = frames[i]
        out.append(Crop(seconds, None, frame))
        if detector is not None:
            out += _object_crops(seconds, frame, detector)
        if background is None:
            continue
        for box in _moving_boxes(thumbs[i], background):
            image, where = _square_crop(frame, box)
            out.append(Crop(seconds, where, image))
    return out
