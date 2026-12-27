"""
homeassistant/svcs_compressor/frigate_archive.py

Headless SVCS compression for Frigate (or any folder of camera files).

Frigate writes 10 second segments to
``recordings/YYYY-MM-DD/HH/<camera>/MM.SS.mp4`` (UTC). This joins one camera's
finished hour without re-encoding, compresses that file with SVCS, and writes
the result to an archive folder. Exports and loose video files are compressed
one at a time.

The source folders are only ever read. Frigate keeps a database entry for every
recording, so changing those files would break its playback.

Nothing is compressed until a switch is turned on: both are off by default.

Settings come from the Home Assistant add-on options file
(/data/options.json) or from SVCS_* environment variables, so the same image
also runs under plain Docker.

Author: Bloodawn (KheivenD).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("svcs.archive")

OPTIONS_FILE = Path("/data/options.json")
VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".ts"}
MAX_ATTEMPTS = 3
# Longer than any hour of footage, so each job produces one output file.
ONE_FILE_SECONDS = 24 * 3600
# A loose file is taken only after it has not changed for this long.
SETTLE_SECONDS = 60


@dataclass
class Settings:
    recordings: Path = Path("/media/frigate/recordings")
    exports: Path = Path("/media/frigate/exports")
    output: Path = Path("/share/svcs/archive")
    cameras: tuple = ()              # empty means every camera
    preset: str = "continuous_cctv"
    archive_recordings: bool = False  # both switches are opt-in
    archive_exports: bool = False
    delay_minutes: int = 10          # wait after an hour ends
    interval_minutes: int = 5
    min_free_gb: float = 5.0


def load_settings(options_file: Path = OPTIONS_FILE, env=None) -> Settings:
    """Defaults, then SVCS_<NAME> variables, then the add-on options file."""
    env = os.environ if env is None else env
    raw = {}
    for name in Settings.__dataclass_fields__:
        value = env.get("SVCS_" + name.upper())
        if value not in (None, ""):
            raw[name] = value
    if options_file.is_file():
        options = json.loads(options_file.read_text(encoding="utf-8"))
        raw.update({k: v for k, v in options.items()
                    if k in Settings.__dataclass_fields__ and v not in (None, "")})

    settings = Settings()
    for name, value in raw.items():
        default = getattr(settings, name)
        if name == "cameras":
            items = value.split(",") if isinstance(value, str) else value
            value = tuple(c.strip() for c in items if c.strip())
        elif isinstance(default, bool):
            value = str(value).strip().lower() in ("1", "true", "yes", "on")
        else:
            value = type(default)(value)
        setattr(settings, name, value)
    return settings


@dataclass
class Job:
    name: str          # for the log
    sources: list      # files to join, in time order
    dest: Path         # where the archive copy goes


def hour_jobs(settings: Settings, now: datetime) -> list:
    """One job per camera per finished hour that has no archive copy yet."""
    jobs = []
    if not settings.recordings.is_dir():
        return jobs
    cutoff = now - timedelta(minutes=settings.delay_minutes)
    for day in sorted(settings.recordings.iterdir()):
        for hour in sorted(day.iterdir()) if day.is_dir() else []:
            try:
                start = datetime.strptime(f"{day.name} {hour.name}", "%Y-%m-%d %H")
            except ValueError:
                continue
            if start.replace(tzinfo=timezone.utc) + timedelta(hours=1) > cutoff:
                continue
            for camera in sorted(hour.iterdir()) if hour.is_dir() else []:
                # Newer Frigate keeps a second, low quality copy of a camera
                # in "<camera>@sub". Archiving it would only duplicate footage.
                if not camera.is_dir() or camera.name.endswith("@sub"):
                    continue
                if settings.cameras and camera.name not in settings.cameras:
                    continue
                dest = (settings.output / camera.name / day.name
                        / f"{camera.name}_{day.name}_{hour.name}.mp4")
                segments = sorted(camera.glob("*.mp4"))
                if segments and not dest.exists():
                    jobs.append(Job(f"{camera.name} {day.name} {hour.name}:00 UTC",
                                    segments, dest))
    return jobs


def export_jobs(settings: Settings, now: datetime) -> list:
    """One job per export that has stopped changing and has no archive copy."""
    jobs = []
    if not settings.exports.is_dir():
        return jobs
    for path in sorted(settings.exports.rglob("*")):
        if path.suffix.lower() not in VIDEO_EXTS or not path.is_file():
            continue
        if now.timestamp() - path.stat().st_mtime < SETTLE_SECONDS:
            continue
        relative = path.relative_to(settings.exports).with_suffix(".mp4")
        dest = settings.output / "exports" / relative
        if not dest.exists():
            jobs.append(Job(f"export {path.name}", [path], dest))
    return jobs


def join_segments(sources: list, joined: Path) -> None:
    """Concatenate segments from one camera without re-encoding them."""
    listing = joined.with_suffix(".txt")
    lines = []
    for source in sources:
        quoted = str(source.resolve()).replace("'", "'\\''")
        lines.append(f"file '{quoted}'\n")
    listing.write_text("".join(lines), encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", str(listing), "-c", "copy", "-movflags", "+faststart", str(joined)],
        check=True,
    )


def probe_frames(video: Path) -> tuple:
    """(number of video frames, frames per second) of a file."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
         "-show_entries", "stream=nb_read_packets,avg_frame_rate",
         "-of", "json", str(video)],
        capture_output=True, text=True, check=True).stdout
    stream = json.loads(out)["streams"][0]
    top, _, bottom = stream["avg_frame_rate"].partition("/")
    fps = float(top) / float(bottom or 1) if float(bottom or 1) else 0.0
    return int(stream["nb_read_packets"]), fps


def warmup_length(frames: int) -> int:
    """How many opening frames the pipeline will use up, given the real footage.

    Modes 1 and 2 learn the background from the first 120 frames (at most a
    tenth of a short clip) and do not write them.
    """
    return 120 if frames >= 1080 else max(15, -(-frames // 9))


def pipeline_keeps_opening() -> bool:
    """SVCS after 4.1.0 writes the warm-up frames, so nothing needs to go in front."""
    from surveillance.engine.pipeline import pipeline

    return hasattr(pipeline._PipelineRun, "_write_opening_frame")


def add_lead_in(original: Path, work: Path) -> Path:
    """Put a copy of the opening frames in front, for the warm-up to use up.

    Without this every archive file would start a few seconds late on an SVCS
    that uses up its warm-up frames. A newer one gets the file as it is.
    """
    if pipeline_keeps_opening():
        return original
    frames, fps = probe_frames(original)
    if frames <= 0 or fps <= 0:
        raise RuntimeError(f"cannot read the frame rate of {original.name}")
    # Two spare frames: a repeated frame is harmless, a missing one is not.
    seconds = (min(warmup_length(frames), frames) + 2) / fps
    head = work / "leadin.mp4"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(original),
         "-t", f"{seconds:.3f}", "-c", "copy", str(head)],
        check=True)
    padded = work / "padded.mp4"
    join_segments([head, original], padded)
    return padded


def compress(source: Path, camera_id: str, work: Path, preset: str) -> Path:
    """Run the SVCS pipeline on one file and return the video it wrote."""
    from surveillance.engine.pipeline.pipeline import run_pipeline
    from surveillance.engine.pipeline.presets import resolve_preset

    cfg = resolve_preset(preset)
    out = work / "out"
    out.mkdir()
    run_pipeline(
        input_source=str(source), camera_id=camera_id, output_dir=str(out),
        segment_seconds=ONE_FILE_SECONDS, mode=cfg["mode"], crf=cfg["crf"],
        background_crf=cfg["background_crf"], codec=cfg["codec"],
        object_filter=cfg["object_filter"],
    )
    made = [p for p in out.glob("*.mp4") if not p.name.endswith(".audio_tmp.mp4")]
    if len(made) != 1 or made[0].stat().st_size == 0:
        raise RuntimeError(f"expected one output video, got {[p.name for p in made]}")
    return made[0]


def publish(video: Path, dest: Path) -> None:
    """Move into place so a half written file never looks finished."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".part")
    shutil.move(str(video), str(partial))
    os.replace(partial, dest)


def run_job(job: Job, settings: Settings) -> None:
    settings.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=settings.output, prefix=".work-") as tmp:
        work = Path(tmp)
        if len(job.sources) == 1:
            original = job.sources[0]
        else:
            original = work / "joined.mp4"
            join_segments(job.sources, original)
        before = original.stat().st_size
        video = compress(add_lead_in(original, work), job.dest.stem, work,
                         settings.preset)
        after = video.stat().st_size
        if after >= before:
            # Never keep an archive copy bigger than the footage it came from.
            log.info("%s: compression did not help, keeping the original", job.name)
            video = work / "original.mp4"
            shutil.copyfile(original, video)
            after = before
        publish(video, job.dest)
    log.info("%s: %.1f MB -> %.1f MB (%s)", job.name, before / 1e6, after / 1e6, job.dest)


def clear_leftovers(settings: Settings) -> None:
    """Remove work folders left behind when the app was stopped mid-job."""
    for leftover in settings.output.glob(".work-*"):
        shutil.rmtree(leftover, ignore_errors=True)


def has_room(settings: Settings) -> bool:
    settings.output.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(settings.output).free / 1e9
    if free < settings.min_free_gb:
        log.warning("Only %.1f GB free in %s (minimum %.1f). Waiting.",
                    free, settings.output, settings.min_free_gb)
        return False
    return True


def scan_once(settings: Settings, failures: dict, now: datetime | None = None) -> int:
    """Run every waiting job. Returns how many finished."""
    now = now or datetime.now(timezone.utc)
    jobs = []
    if settings.archive_exports:
        jobs += export_jobs(settings, now)
    if settings.archive_recordings:
        jobs += hour_jobs(settings, now)
    done = 0
    for job in jobs:
        if failures.get(job.dest, 0) >= MAX_ATTEMPTS:
            continue
        if not has_room(settings):
            break
        try:
            run_job(job, settings)
            done += 1
        except Exception as exc:  # one bad file must not stop the rest
            failures[job.dest] = failures.get(job.dest, 0) + 1
            log.error("%s failed (try %d of %d): %s",
                      job.name, failures[job.dest], MAX_ATTEMPTS, exc)
    return done


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Compress Frigate footage with SVCS.")
    parser.add_argument("--once", action="store_true", help="run one pass and exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(message)s")
    settings = load_settings()
    log.info("Recordings: %s  Exports: %s  Archive: %s  Preset: %s",
             settings.recordings, settings.exports, settings.output, settings.preset)
    if not (settings.archive_recordings or settings.archive_exports):
        log.info("Nothing to do yet: turn on archive_recordings or archive_exports.")
    clear_leftovers(settings)
    failures: dict = {}
    while True:
        scan_once(settings, failures)
        if args.once:
            return 0
        time.sleep(max(1, settings.interval_minutes) * 60)


if __name__ == "__main__":
    sys.exit(main())
