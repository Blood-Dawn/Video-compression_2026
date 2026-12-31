"""
Labeling: look at a video frame by frame, fix the boxes, export them.

The starting boxes come from the Deep search scan of the video, when there is
one. Frames are cut with FFmpeg, so any format the app can read can be
labelled, whether or not the browser can play it.
"""
from __future__ import annotations

import json
import subprocess
import zipfile
from datetime import datetime
from pathlib import Path

from surveillance.crypto.encryption import encrypt_file
from surveillance.engine.labeling import export, tracks as label_tracks
from surveillance.engine.search.deep_scan import SAMPLE_SECONDS
from surveillance.media.ffmpeg import LOCAL_INPUT_PROTOCOLS, ffmpeg_path, ffprobe_path
from surveillance.storage.db import deep_objects, video_labels

EXPORT_FOLDER = "Label exports"
_FRAME_WIDTH = 1280
MIN_PASSWORD = 8


def video_info(path: Path) -> dict:
    """name, width, height, fps, frames and duration. ValueError when FFmpeg cannot say."""
    cmd = [ffprobe_path(), "-v", "error", *LOCAL_INPUT_PROTOCOLS, "-select_streams", "v:0",
           "-show_entries", "stream=width,height,avg_frame_rate:format=duration",
           "-of", "json", str(path)]
    try:
        out = json.loads(subprocess.run(cmd, capture_output=True, timeout=30, text=True).stdout)
        stream, duration = out["streams"][0], float(out["format"]["duration"])
        top, bottom = stream["avg_frame_rate"].split("/")
        fps = float(top) / float(bottom)
        width, height = int(stream["width"]), int(stream["height"])
    except (OSError, KeyError, IndexError, ValueError, ZeroDivisionError,
            subprocess.SubprocessError) as exc:
        raise ValueError("that video could not be read") from exc
    if fps <= 0 or duration <= 0:
        raise ValueError("that video could not be read")
    return {"name": path.name, "width": width, "height": height, "fps": fps,
            "duration": duration, "frames": max(round(duration * fps), 1)}


def frame_jpeg(path: Path, seconds: float) -> bytes:
    """The picture at ``seconds``, at most 1280 wide."""
    info = video_info(path)
    last = (info["frames"] - 1) / info["fps"]
    # Just before the frame's own time, so rounding never skips to the next one.
    start = max(min(seconds, last) - 0.5 / info["fps"], 0.0)
    cmd = [ffmpeg_path(), "-v", "error", "-nostdin", "-ss", f"{start:.4f}",
           *LOCAL_INPUT_PROTOCOLS, "-i", str(path), "-frames:v", "1", "-vf", f"scale='min({_FRAME_WIDTH},iw)':-2",
           "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "3", "-"]
    picture = subprocess.run(cmd, capture_output=True, timeout=60).stdout
    if not picture:
        raise ValueError("no picture at that time")
    return picture


def from_deep_search(db_path: Path, path: Path, duration: float) -> list[dict]:
    """Starting tracks from this video's scan; empty when it was never scanned."""
    deep_objects.ensure_tables(db_path)
    found = [label_tracks.from_scan(name, boxes, SAMPLE_SECONDS, duration)
             for name, boxes in deep_objects.box_paths(db_path, str(path))]
    return label_tracks.clean(found)


def load(db_path: Path, path: Path, fresh: bool = False) -> dict:
    """The video's facts and its tracks: saved ones, else the scan's."""
    info = video_info(path)
    saved = None if fresh else video_labels.load(db_path, str(path))
    if saved is None:
        tracks, when = from_deep_search(db_path, path, info["duration"]), ""
    else:
        tracks, when = saved
    return {"video": info, "tracks": tracks, "saved_at": when}


def save(db_path: Path, path: Path, tracks) -> int:
    """Keep the editor's tracks. Returns how many there are."""
    cleaned = label_tracks.clean(tracks)
    video_labels.save(db_path, str(path), cleaned, datetime.now().isoformat(timespec="seconds"))
    return len(cleaned)


def _write_bundle(target: Path, path: Path, tracks: list, info: dict, with_video: bool) -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("annotations.xml", export.cvat_xml(tracks, info))
        bundle.writestr("annotations.coco.json", export.coco_json(tracks, info))
        if with_video:
            # Video is already compressed; storing it as is saves the time.
            bundle.write(path, path.name, compress_type=zipfile.ZIP_STORED)


def export_bundle(db_path: Path, path: Path, out_dir: Path, with_video: bool,
                  password: str = "") -> Path:
    """A zip of the labels (and the video), encrypted when a password is given."""
    if password and len(password) < MIN_PASSWORD:
        raise ValueError(f"use a password of at least {MIN_PASSWORD} characters")
    current = load(db_path, path)
    if not current["tracks"]:
        raise ValueError("there are no labels to export")
    folder = out_dir / EXPORT_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    target = folder / f"{path.stem}-labels-{stamp}.zip"
    part = target.with_suffix(".part")
    try:
        _write_bundle(part, path, current["tracks"], current["video"], with_video)
        if password:
            return encrypt_file(part, password=password, delete_original=False,
                                output_path=target.with_name(target.name + ".enc"))
        part.replace(target)
        return target
    finally:
        part.unlink(missing_ok=True)
