#!/usr/bin/env python3
"""
SVCS feature test: run every feature for real and show what happened.

This is separate from the pytest suite in tests/. It does not import any of
those tests or their helpers. It builds its own input videos, calls the real
code and a real HTTP server, checks the results against things it can measure
itself (ffprobe, SHA-256, pixel values, known positions of a drawn shape),
and keeps every output file so you can open it and look.

    uv run python scripts/dev/feature_test.py                 everything it can
    uv run python scripts/dev/feature_test.py --list          section names
    uv run python scripts/dev/feature_test.py --only crypto,http_library
    uv run python scripts/dev/feature_test.py --break encryption
                                                              prove it can fail

If uv says "did not find executable at ...\\AppData\\Roaming\\uv\\python\\...", the Python
that .venv points to is missing for your account. Run "uv python install 3.13"
(or the exact version in the message), then run the script again.

Results are PASS, FAIL or SKIP. A SKIP is something that did not run, with
the reason. It is never counted as a pass.

Your installed SVCS is not touched. Settings, keys, tokens and recordings all
go to a sandbox folder inside the report folder, and the script compares your
real SVCS folders before and after to show they did not change.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import hmac
import importlib
import json
import os
import pkgutil
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlencode

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"


# ──────────────────────────────────────────────────────────────────────────
# Command line
# ──────────────────────────────────────────────────────────────────────────
def parse_args():
    p = argparse.ArgumentParser(description="Run every SVCS feature and check the result.")
    p.add_argument("--out", help="report folder (default: test_reports/feature_<time>)")
    p.add_argument("--only", help="comma separated section names to run")
    p.add_argument("--list", action="store_true", help="list the sections and exit")
    p.add_argument("--video", action="append", default=[],
                   help="one of your own videos to run through modes and detection (repeatable)")
    p.add_argument("--download", action="store_true",
                   help="download the AI search models (about 460 MB) and MediaMTX if missing")
    p.add_argument("--rtsp-url", action="append", default=[],
                   help="RTSP camera or public test stream to record from (repeatable); "
                        "replaces the built-in public ones")
    p.add_argument("--pytest", action="store_true", help="also run the existing pytest suite")
    p.add_argument("--android", action="store_true", help="also run the Android unit tests (needs a JDK)")
    p.add_argument("--ui", action="store_true",
                   help="also click through the dashboard in a browser (needs playwright)")
    p.add_argument("--break", dest="sabotage", choices=["encryption", "motion", "compression"],
                   help="deliberately break one feature, to see this script report FAIL")
    p.add_argument("--no-coverage", action="store_true", help="skip line coverage (runs faster)")
    return p.parse_args()


ARGS = parse_args()
STAMP = datetime.now().strftime("%Y%m%d_%H%M%S")
OUT = Path(ARGS.out or REPO / "test_reports" / f"feature_{STAMP}").resolve()
BOX = OUT / "sandbox"          # pretend user profile
MEDIA = OUT / "inputs"         # videos this script makes
WORK = OUT / "work"            # everything SVCS writes


# ──────────────────────────────────────────────────────────────────────────
# Remember what the real user folders look like, then move into the sandbox
# ──────────────────────────────────────────────────────────────────────────
def real_user_dirs() -> list[Path]:
    home = Path.home()
    dirs = [home / "Videos" / "SVCS", home / "Movies" / "SVCS", home / ".svcs"]
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs.append(Path(local) / "SVCS")
    elif sys.platform == "darwin":
        dirs.append(home / "Library" / "Application Support" / "SVCS")
    else:
        dirs.append(home / ".local" / "share" / "SVCS")
    return dirs


def snapshot(dirs: list[Path], cap: int = 20000) -> dict:
    """path -> (size, mtime) for every file, so changes can be detected."""
    seen = {}
    for root in dirs:
        if not root.is_dir():
            continue
        for base, _sub, files in os.walk(root):
            for name in files:
                f = Path(base) / name
                with contextlib.suppress(OSError):
                    st = f.stat()
                    seen[str(f)] = (st.st_size, st.st_mtime_ns)
                if len(seen) >= cap:
                    return seen
    return seen


REAL_DIRS = real_user_dirs()
REAL_BEFORE = snapshot(REAL_DIRS)


def installed_models() -> Path | None:
    """AI search models your installed SVCS already downloaded (read only)."""
    for base in REAL_DIRS:
        if base.is_dir():
            for found in base.rglob("siglip2-base-patch16-224"):
                if found.is_dir():
                    return found
    return None


def sandbox_env() -> dict:
    home = BOX / "home"
    local = BOX / "localappdata"
    for d in (home / "Videos", local, BOX / "roaming", BOX / "xdg_data",
              BOX / "xdg_config", BOX / "xdg_cache"):
        d.mkdir(parents=True, exist_ok=True)
    return {
        "HOME": str(home), "USERPROFILE": str(home),
        "LOCALAPPDATA": str(local), "APPDATA": str(BOX / "roaming"),
        "WIN_PD_OVERRIDE_LOCAL_APPDATA": str(local),
        "XDG_DATA_HOME": str(BOX / "xdg_data"),
        "XDG_CONFIG_HOME": str(BOX / "xdg_config"),
        "XDG_CACHE_HOME": str(BOX / "xdg_cache"),
        "OneDrive": "", "OneDriveConsumer": "", "OneDriveCommercial": "",
        "SVCS_HTTPS": "0",
        "PYTHONUTF8": "1",
        "SVCS_SEARCH_MODEL_DIR": str(installed_models() or REPO / "test_reports" / "model_cache"),
    }


ORIGINAL_ENV = dict(os.environ)
os.environ.update(sandbox_env())
os.environ.pop("SVCS_NO_AUTO_YOLO", None)
for _d in (MEDIA, WORK):
    _d.mkdir(parents=True, exist_ok=True)


class _SandboxDirs:
    """Stands in for platformdirs, so no OS API can point at the real profile."""

    def __init__(self, *_a, **_k):
        self.user_data_dir = str(BOX / "data" / "SVCS")
        self.user_config_dir = str(BOX / "config" / "SVCS")
        self.user_cache_dir = str(BOX / "cache" / "SVCS")


import platformdirs  # noqa: E402

platformdirs.PlatformDirs = _SandboxDirs
sys.path.insert(0, str(SRC))

COVERAGE = None
if not ARGS.no_coverage and not ARGS.list:
    try:
        import coverage
        COVERAGE = coverage.Coverage(source=[str(SRC / "surveillance")],
                                     data_file=str(OUT / ".coverage"))
        COVERAGE.start()
    except ImportError:
        pass

import cv2  # noqa: E402
import numpy as np  # noqa: E402


# ──────────────────────────────────────────────────────────────────────────
# Tiny test harness: every check prints what it did and what it saw
# ──────────────────────────────────────────────────────────────────────────
class Skip(Exception):
    pass


class Tee:
    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for s in self.streams:
            try:
                s.write(text)
            except UnicodeEncodeError:
                s.write(text.encode("ascii", "replace").decode())
        return len(text)

    def flush(self):
        for s in self.streams:
            s.flush()

    def isatty(self):
        return False


RESULTS: list[dict] = []
SECTIONS: list = []
CURRENT = [""]


def section(name: str, title: str):
    def wrap(fn):
        SECTIONS.append((name, title, fn))
        return fn
    return wrap


def say(*parts):
    print("        " + " ".join(str(p) for p in parts), flush=True)


def expect(condition, message: str):
    if not condition:
        raise AssertionError(message)


@contextlib.contextmanager
def check(title: str):
    number = len(RESULTS) + 1
    print(f"\n  [{number:03d}] {title}", flush=True)
    started = time.time()
    status, why = "PASS", ""
    try:
        yield
    except Skip as s:
        status, why = "SKIP", str(s)
    except KeyboardInterrupt:
        raise
    except BaseException as exc:  # noqa: BLE001 - a crash in a feature is a FAIL
        status, why = "FAIL", f"{type(exc).__name__}: {exc}"
        for line in traceback.format_exc().rstrip().splitlines():
            print("        | " + line)
    took = time.time() - started
    RESULTS.append({"n": number, "section": CURRENT[0], "title": title,
                    "status": status, "why": why, "seconds": round(took, 2)})
    print(f"        => {status} ({took:.1f}s){'  ' + why if why else ''}", flush=True)


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(cmd: list, timeout: int = 900, env: dict | None = None, cwd: Path = REPO):
    say("$", subprocess.list2cmdline([str(c) for c in cmd]))
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=timeout,
                       env=env, cwd=cwd, errors="replace")
    say("exit code", r.returncode)
    return r


def tail(text: str, n: int = 8):
    for line in (text or "").strip().splitlines()[-n:]:
        say("  |", line[:200])


# ──────────────────────────────────────────────────────────────────────────
# Independent measurements (ffprobe, not SVCS code)
# ──────────────────────────────────────────────────────────────────────────
def ffmpeg_tool(name: str) -> str:
    from surveillance.media.ffmpeg import ffmpeg_path, ffprobe_path
    return ffmpeg_path() if name == "ffmpeg" else ffprobe_path()


def probe(path: Path) -> dict:
    r = subprocess.run(
        [ffmpeg_tool("ffprobe"), "-v", "error", "-count_frames", "-select_streams", "v:0",
         "-show_entries", "stream=codec_name,width,height,nb_read_frames:format=duration,size",
         "-of", "json", str(path)], capture_output=True, text=True, timeout=300)
    expect(r.returncode == 0, f"ffprobe cannot read {path.name}: {r.stderr[:200]}")
    data = json.loads(r.stdout)
    expect(data.get("streams"), f"{path.name} has no video stream")
    s = data["streams"][0]
    return {"codec": s["codec_name"], "width": int(s["width"]), "height": int(s["height"]),
            "frames": int(s.get("nb_read_frames") or 0),
            "duration": float(data["format"].get("duration") or 0),
            "size": int(data["format"]["size"])}


def read_frames(path: Path):
    """Decode every frame with FFmpeg, not with the code under test."""
    info = probe(path)
    width, height = info["width"], info["height"]
    proc = subprocess.Popen([ffmpeg_tool("ffmpeg"), "-v", "error", "-i", str(path), "-map", "0:v:0",
                             "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                            stdout=subprocess.PIPE)
    try:
        while True:
            raw = proc.stdout.read(width * height * 3)
            if len(raw) < width * height * 3:
                return
            yield np.frombuffer(raw, np.uint8).reshape(height, width, 3).copy()
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()


def opencv_frame_count(path: Path) -> int:
    """How many frames OpenCV (what SVCS's demo, search and thumbnails use) can read."""
    cap = cv2.VideoCapture(str(path))
    n = 0
    try:
        while cap.read()[0]:
            n += 1
    finally:
        cap.release()
    return n


def psnr(a: np.ndarray, b: np.ndarray) -> float:
    mse = float(np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2))
    return 99.0 if mse == 0 else 10 * np.log10(255 * 255 / mse)


def videos_in(folder: Path) -> list:
    return sorted(p for p in Path(folder).rglob("*.mp4") if ".partial" not in p.name)


# ──────────────────────────────────────────────────────────────────────────
# Input videos with a known answer
# ──────────────────────────────────────────────────────────────────────────
FPS, W, H = 25, 640, 360


def square_position(i: int):
    """Where the bright square is in frame i. None during the empty lead-in."""
    if i < 150:               # empty scene while the background model learns
        return None
    x = 40 + (i - 150) * 3
    return (x, 140, 90, 90) if x + 90 < W else None


def make_square_video(path: Path, frames: int = 300) -> Path:
    if path.exists():
        return path
    rng = np.random.default_rng(7)
    background = cv2.GaussianBlur(rng.integers(40, 120, (H, W, 3), np.uint8), (0, 0), 2)
    cmd = [ffmpeg_tool("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-crf", "12",
           "-pix_fmt", "yuv420p", str(path)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for i in range(frames):
        frame = background.copy()
        pos = square_position(i)
        if pos:
            x, y, w, h = pos
            frame[y:y + h, x:x + w] = (240, 240, 240)
            cv2.line(frame, (x, y), (x + w, y + h), (20, 20, 200), 6)
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    expect(proc.wait() == 0, "ffmpeg could not build the test video")
    return path


def square_video() -> Path:
    return make_square_video(MEDIA / "moving_square.mp4")


def sample_clips() -> list:
    return sorted((REPO / "data" / "samples" / "test_footage").glob("*.mp4"))


def real_clip() -> Path:
    """A short piece of real footage with people in it."""
    if ARGS.video:
        return Path(ARGS.video[0]).resolve()
    clips = sample_clips()
    if not clips:
        raise Skip("no sample footage in data/samples/test_footage and no --video given")
    source = next((c for c in clips if "crossing_4401" in c.name), clips[0])
    short = MEDIA / "real_people_8s.mp4"
    if not short.exists():
        r = subprocess.run([ffmpeg_tool("ffmpeg"), "-y", "-v", "error", "-i", str(source), "-t", "8",
                            "-vf", "scale=960:-2", "-an", "-c:v", "libx264", "-crf", "18", str(short)])
        expect(r.returncode == 0, "could not cut the sample clip")
    return short


def child_env() -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    return env


# ══════════════════════════════════════════════════════════════════════════
# 1. Environment
# ══════════════════════════════════════════════════════════════════════════
@section("environment", "Environment and sandbox")
def s_environment():
    with check("SVCS writes go to the sandbox, not to your real profile"):
        from surveillance.storage import paths
        for label, value in (("data", paths.data_dir()), ("cache", paths.cache_dir()),
                             ("videos", paths.default_videos_dir())):
            say(label, "->", value)
            expect(BOX in Path(value).resolve().parents, f"{label} folder escaped the sandbox")

    with check("Every Python module in SVCS imports"):
        import surveillance
        names = [m.name for m in pkgutil.walk_packages(surveillance.__path__, "surveillance.")]
        broken = []
        for name in names:
            try:
                importlib.import_module(name)
            except Exception as exc:  # noqa: BLE001
                broken.append(f"{name}: {exc}")
        say(len(names), "modules tried")
        for line in broken:
            say("broken:", line)
        expect(not broken, f"{len(broken)} modules failed to import")

    with check("FFmpeg and ffprobe run"):
        for tool in ("ffmpeg", "ffprobe"):
            r = run([ffmpeg_tool(tool), "-version"])
            say((r.stdout or "").splitlines()[0])
            expect(r.returncode == 0, f"{tool} does not run")

    with check("ONNX Runtime and the graphics card"):
        import onnxruntime
        from surveillance.engine.onnx_runtime import gpu_provider
        say("onnxruntime", onnxruntime.__version__, onnxruntime.get_available_providers())
        say("provider SVCS will use for 'auto':", gpu_provider("auto") or "CPU (no GPU provider)")
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            smi = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
                                 capture_output=True, text=True, timeout=10)
            say("nvidia-smi:", smi.stdout.strip() or "nothing")

    with check("Version numbers agree across files"):
        import re
        import tomllib
        version = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        r = run([sys.executable, REPO / "scripts" / "release" / "stamp_release_version.py",
                 version, "--check"])
        tail(r.stdout + r.stderr)
        expect(re.fullmatch(r"\d+\.\d+\.\d+", version) and r.returncode == 0,
               "release version stamps disagree")


# ══════════════════════════════════════════════════════════════════════════
# 2. Motion detection, checked against the known square position
# ══════════════════════════════════════════════════════════════════════════
@section("motion", "Motion detection (MOG2, KNN, GMG, night mode)")
def s_motion():
    from surveillance.engine.motion.background_subtraction import BackgroundSubtractor
    video = square_video()

    def overlap(region, truth):
        ax, ay, aw, ah = region
        bx, by, bw, bh = truth
        ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
        iy = max(0, min(ay + ah, by + bh) - max(ay, by))
        return ix * iy / float(bw * bh)

    for method, night in (("MOG2", False), ("KNN", False), ("GMG", False), ("MOG2", True)):
        with check(f"{method}{' night mode' if night else ''} finds the square where it really is"):
            extra = {}
            if method == "GMG":
                extra["history"] = 120
                say("GMG reports nothing until it has seen `history` frames. The SVCS default is")
                say("500 (20 s at 25 fps), so this short test lowers it to 120.")
            sub = BackgroundSubtractor(method=method, night_mode=night, **extra)
            hits = present = false_alarms = 0
            for i, frame in enumerate(read_frames(video)):
                mask = sub.apply(frame)
                regions = [] if ARGS.sabotage == "motion" else sub.get_foreground_regions(mask)
                truth = square_position(i)
                if truth:
                    present += 1
                    hits += any(overlap(r.to_tuple(), truth) > 0.5 for r in regions)
                elif 125 < i < 150:
                    false_alarms += bool(regions)
            say(f"square found in {hits} of {present} frames; "
                f"{false_alarms} of 24 empty frames raised an alarm")
            expect(present > 0 and hits / present >= 0.8, "missed the square too often")
            expect(false_alarms <= 3, "too many false alarms on an empty scene")


# ══════════════════════════════════════════════════════════════════════════
# 3. Object detection
# ══════════════════════════════════════════════════════════════════════════
@section("detection", "Object detection, pose, object filter")
def s_detection():
    with check("YOLOv8n finds people or vehicles in real footage and draws them"):
        from surveillance.engine.detection.onnx_backend import YoloOnnxDetector
        det = YoloOnnxDetector()
        expect(det.available, "detector model did not load")
        clip = real_clip()
        counts: dict = {}
        best, best_frame = [], None
        for i, frame in enumerate(read_frames(clip)):
            if i % 25:
                continue
            found = det.infer(frame)
            for d in found:
                counts[d.class_name] = counts.get(d.class_name, 0) + 1
            if len(found) > len(best):
                best, best_frame = found, frame.copy()
        say("source:", clip.name)
        say("detections over sampled frames:", counts)
        expect(best, "nothing was detected")
        for d in best:
            x1, y1, x2, y2 = d.xyxy
            cv2.rectangle(best_frame, (x1, y1), (x2, y2), (0, 255, 255), 2)
            cv2.putText(best_frame, f"{d.class_name} {d.score:.2f}", (x1, max(15, y1 - 4)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
        out = WORK / "detections.jpg"
        cv2.imwrite(str(out), best_frame)
        say("open this and check the boxes yourself:", out)

    with check("Object filter keeps a region with a person and drops an empty one"):
        from surveillance.engine.detection.object_filter import ObjectFilter
        from surveillance.engine.detection.onnx_backend import YoloOnnxDetector
        from surveillance.engine.motion.background_subtraction import ForegroundRegion
        det = YoloOnnxDetector(confidence=0.4)
        frame = person = None
        for i, f in enumerate(read_frames(real_clip())):
            if i % 25:
                continue
            people = [d for d in det.infer(f) if d.class_name in ("person", "car")]
            if people:
                frame, person = f, max(people, key=lambda d: d.score)
                break
        if frame is None:
            raise Skip("no person or car in this clip to use as ground truth")
        x1, y1, x2, y2 = person.xyxy
        real = ForegroundRegion(x1, y1, x2 - x1, y2 - y1, (x2 - x1) * (y2 - y1))
        blank = np.full_like(frame, 90)
        kept_real = ObjectFilter(use_suppression=False).filter(frame, [real])
        kept_blank = ObjectFilter(use_suppression=False).filter(blank, [real])
        say(f"real {person.class_name}: kept {len(kept_real)}; plain grey frame: kept {len(kept_blank)}")
        expect(len(kept_real) == 1 and len(kept_blank) == 0, "filter did not separate them")

    with check("Pose model (person keypoints)"):
        from surveillance.engine.detection.pose_onnx_backend import YoloPoseOnnxDetector
        pose = YoloPoseOnnxDetector()
        if not pose.available:
            raise Skip("yolov8n-pose.onnx is not in the repo root (scripts/release/export_onnx_models.py pose)")
        total = sum(len(pose.infer(f)) for i, f in enumerate(read_frames(real_clip())) if i % 25 == 0)
        say("pose detections:", total)
        expect(total > 0, "no poses found")

    with check("D-FINE detector used by Deep search"):
        from surveillance.engine.search import model_files
        from surveillance.engine.search.object_detector import DFineDetector
        path = model_files.detector_path()
        if not path.is_file():
            if not ARGS.download:
                raise Skip("model not downloaded (run with --download)")
            model_files.download_detector()
        det = DFineDetector(path)
        found = det.infer(next(iter(read_frames(real_clip()))))
        say("objects in first frame:", len(found), [str(f)[:70] for f in found[:3]])
        expect(found, "D-FINE found nothing in real footage")


# ══════════════════════════════════════════════════════════════════════════
# 4. The four compression modes
# ══════════════════════════════════════════════════════════════════════════
def pipeline(video: Path, out: Path, **kw) -> list:
    from surveillance.engine.pipeline.pipeline import run_pipeline
    args = dict(input_source=str(video), camera_id="test", output_dir=str(out), object_filter=False)
    args.update(kw)
    say("run_pipeline", {k: v for k, v in args.items() if k not in ("input_source", "output_dir")})
    run_pipeline(**args)
    return videos_in(out)


@section("modes", "Compression modes 0 to 3")
def s_modes():
    video = square_video()
    source = probe(video)
    table = []
    for mode in ("mode0", "mode1", "mode2", "mode3"):
        with check(f"{mode}: writes a playable file that still shows the square"):
            out = WORK / "modes" / mode
            shutil.rmtree(out, ignore_errors=True)
            if ARGS.sabotage == "compression":
                out.mkdir(parents=True)
                (out / "broken.mp4").write_bytes(b"not a video" * 100)
                files = videos_in(out)
            else:
                files = pipeline(video, out, mode=mode)
            expect(files, "no video was written")
            total_frames = total_size = 0
            brightest = 0
            for f in files:
                info = probe(f)
                say(f.name, info)
                total_frames += info["frames"]
                total_size += info["size"]
                for frame in read_frames(f):
                    brightest = max(brightest, int((frame.min(axis=2) > 200).sum()))
            table.append((mode, total_frames, total_size))
            say(f"source {source['size']:,} bytes, {source['frames']} frames; "
                f"output {total_size:,} bytes, {total_frames} frames "
                f"({source['size'] / total_size:.1f}x smaller)")
            say("most bright-square pixels in one output frame:", brightest, "(the square is 8100)")
            expect(total_size < source["size"], "output is not smaller than the source")
            expect(brightest > 4000, "the moving square is not visible in the output")
            if mode == "mode0":
                expect(total_frames == source["frames"], "mode0 must keep every frame")
            elif mode == "mode2":
                say("mode2 keeps every frame after the warmup")
                expect(source["frames"] - 130 <= total_frames <= source["frames"], "frames were lost")
            else:
                say(f"{mode} keeps only frames with movement; the square is on screen for 150 frames")
                expect(140 <= total_frames <= 175, "kept the wrong number of frames")
            expect((out / "metadata.db").is_file(), "no metadata.db")

    with check("mode0 output still looks like the source"):
        files = videos_in(WORK / "modes" / "mode0")
        if not files:
            raise Skip("mode0 produced nothing")
        out_frames = [f for p in files for f in read_frames(p)]
        src_frames = list(read_frames(video))
        i = 200
        x, y, w, h = square_position(i)
        fg = psnr(src_frames[i][y:y + h, x:x + w], out_frames[i][y:y + h, x:x + w])
        whole = psnr(src_frames[i], out_frames[i])
        cv2.imwrite(str(WORK / "mode0_source_vs_output.png"), np.hstack([src_frames[i], out_frames[i]]))
        say(f"quality inside the square {fg:.1f} dB, whole frame {whole:.1f} dB (above 30 is good)")
        say("compare:", WORK / "mode0_source_vs_output.png")
        expect(fg > 28 and whole > 30, "output is visibly degraded")

    for mode in ("mode2", "mode3"):
        with check(f"OpenCV can read back what {mode} wrote (AV1 video)"):
            files = videos_in(WORK / "modes" / mode)
            if not files:
                raise Skip(f"{mode} produced nothing")
            for f in files:
                want, got = probe(f)["frames"], opencv_frame_count(f)
                say(f.name, f"FFmpeg counts {want} frames, OpenCV reads {got}")
                expect(got == want, "SVCS's demo and search cannot read this video on this computer")

    for extra in ARGS.video:
        for mode in ("mode0", "mode1", "mode2", "mode3"):
            with check(f"your video {Path(extra).name} in {mode}"):
                out = WORK / "yours" / Path(extra).stem / mode
                shutil.rmtree(out, ignore_errors=True)
                files = pipeline(Path(extra).resolve(), out, mode=mode, object_filter=None)
                size = sum(probe(f)["size"] for f in files)
                say(f"{Path(extra).stat().st_size:,} -> {size:,} bytes in {len(files)} file(s), see {out}")
                expect(files or mode in ("mode2", "mode3"), "no output")

    if table:
        print("\n        mode    frames        bytes")
        for mode, frames, size in table:
            print(f"        {mode}  {frames:7d}  {size:11,d}")


@section("options", "Pipeline options and presets")
def s_options():
    video = square_video()
    variants = {
        "codec libx264 crf 30": dict(codec="libx264", crf=30, background_crf=45),
        "codec libsvtav1": dict(codec="libsvtav1"),
        "denoise hqdn3d": dict(denoise="hqdn3d"),
        "region of interest QP": dict(roi_qp=True),
        "bitrate cap 800 kbps": dict(max_bitrate_kbps=800),
        "GOP 2 seconds": dict(gop_seconds=2),
        "background method KNN": dict(bg_method="KNN"),
        "short segments (4 s)": dict(segment_seconds=4),
        "bicubic enhance and upscale": dict(enhance=True, enhance_model="bicubic", enhance_scale=2,
                                            upscale_output=True),
        "burned-in overlays": dict(overlays=True),
        "object filter on": dict(object_filter=True),
    }
    for name, kw in variants.items():
        with check(f"option: {name}"):
            out = WORK / "options" / name.replace(" ", "_")
            shutil.rmtree(out, ignore_errors=True)
            files = pipeline(video, out, mode="mode0", **kw)
            expect(files, "no video was written")
            infos = [probe(f) for f in files]
            for f, info in zip(files, infos):
                say(f.name, info)
            if "segments" in name:
                expect(len(files) >= 3, "expected the video to be split into segments")
            if "libsvtav1" in name:
                expect(infos[0]["codec"] == "av1", "codec is not AV1")
            if "libx264" in name:
                expect(infos[0]["codec"] == "h264", "codec is not H.264")
            if "upscale" in name:
                expect(infos[0]["width"] == W * 2, "output was not upscaled")

    with check("target quality (VMAF) search"):
        r = subprocess.run([ffmpeg_tool("ffmpeg"), "-hide_banner", "-filters"],
                           capture_output=True, text=True)
        if "libvmaf" not in r.stdout:
            raise Skip("this FFmpeg build has no libvmaf")
        from surveillance.engine.compression.vmaf_target import find_crf_for_target
        res = find_crf_for_target(video, "libx264", 23, target_vmaf=90, use_cache=False)
        say(res)
        expect(res.used_target, "search fell back to the fixed quality value")

    with check("every preset is valid and encodes"):
        from surveillance.engine.pipeline.presets import list_presets, resolve_preset, validate_encode_config
        for item in list_presets():
            key = item["key"] if isinstance(item, dict) else item
            cfg = resolve_preset(key)
            validate_encode_config(cfg)
            out = WORK / "presets" / str(key)
            shutil.rmtree(out, ignore_errors=True)
            wanted = {k: cfg[k] for k in ("mode", "codec", "crf", "background_crf", "bg_method") if k in cfg}
            if wanted.get("codec") == "auto":
                wanted.pop("codec")
            files = pipeline(video, out, **wanted)
            say(key, "->", sum(f.stat().st_size for f in files), "bytes")
            expect(files, f"preset {key} wrote nothing")

    with check("a bad option is rejected"):
        from surveillance.engine.pipeline.presets import validate_encode_config
        try:
            validate_encode_config({"mode": "mode9"})
        except ValueError as exc:
            say("rejected:", exc)
        else:
            raise AssertionError("mode9 was accepted")

    with check("auto content detection recommends a preset"):
        from surveillance.engine.pipeline.content_detect import detect_content
        rec = detect_content(str(video))
        say(rec.preset, "because", rec.reason)
        expect(rec.preset, "no preset returned")

    with check("pipeline command line"):
        out = WORK / "cli"
        shutil.rmtree(out, ignore_errors=True)
        say("uses real footage: the command line has the object filter on, which drops a drawn square")
        r = run([sys.executable, "-m", "surveillance.engine.pipeline.pipeline", "--input", real_clip(),
                 "--output", out, "--mode", "mode1"], env=child_env())
        tail(r.stdout + r.stderr)
        expect(r.returncode == 0 and videos_in(out), "command line run failed")


# ══════════════════════════════════════════════════════════════════════════
# 5. Encryption and integrity
# ══════════════════════════════════════════════════════════════════════════
@section("crypto", "Encryption, unlock tool, integrity manifest")
def s_crypto():
    from surveillance.crypto import encryption
    from surveillance.crypto import svcs_unlock
    real_encrypt = encryption.encrypt_file
    if ARGS.sabotage == "encryption":
        def fake_encrypt(path, password=None, key=None, delete_original=True, output_path=None):
            out = Path(output_path or str(path) + ".enc")
            shutil.copy2(path, out)          # "encrypts" by copying: must be caught
            return out
        encryption.encrypt_file = fake_encrypt

    source = MEDIA / "secret.mp4"
    shutil.copy2(square_video(), source)
    original = sha256(source)

    for label, kwargs in (("password", {"password": "correct horse battery"}),
                          ("key file", {"key": encryption.generate_key()})):
        with check(f"AES-256-GCM with a {label}: scrambled, then restored byte for byte"):
            enc = encryption.encrypt_file(source, delete_original=False,
                                          output_path=WORK / f"secret_{label[:3]}.mp4.enc", **kwargs)
            blob = Path(enc).read_bytes()
            say(f"{source.stat().st_size:,} bytes -> {len(blob):,} bytes")
            say("first 16 bytes of source:", source.read_bytes()[:16].hex())
            say("first 16 bytes of .enc:  ", blob[:16].hex())
            expect(b"ftyp" not in blob[:64], "the .enc file still has a readable MP4 header")
            expect(blob != source.read_bytes(), "the .enc file is just a copy")
            back = encryption.decrypt_file(enc, output_path=WORK / f"restored_{label[:3]}.mp4", **kwargs)
            say("sha256 original ", original)
            say("sha256 restored ", sha256(back))
            expect(sha256(back) == original, "restored file differs")

        with check(f"wrong {label} is refused"):
            wrong = {"password": "nope"} if "password" in kwargs else {"key": encryption.generate_key()}
            try:
                encryption.decrypt_file(WORK / f"secret_{label[:3]}.mp4.enc",
                                        output_path=WORK / "should_not_exist.mp4", **wrong)
            except Exception as exc:  # noqa: BLE001
                say("refused:", type(exc).__name__, exc)
            else:
                raise AssertionError("decrypted with the wrong secret")
    encryption.encrypt_file = real_encrypt

    with check("a tampered encrypted file is refused"):
        blob = bytearray((WORK / "secret_pas.mp4.enc").read_bytes())
        blob[len(blob) // 2] ^= 0x01
        (WORK / "tampered.mp4.enc").write_bytes(blob)
        try:
            encryption.decrypt_file(WORK / "tampered.mp4.enc", password="correct horse battery",
                                    output_path=WORK / "tampered.mp4")
        except Exception as exc:  # noqa: BLE001
            say("refused:", exc)
        else:
            raise AssertionError("one flipped bit went unnoticed")

    with check("SVCS Unlock opens an encrypted clip and cleans up"):
        opened = svcs_unlock.unlock(WORK / "secret_pas.mp4.enc", password="correct horse battery")
        say("opened at", opened)
        expect(sha256(opened) == original, "unlocked file differs")
        svcs_unlock.cleanup(opened)
        expect(not Path(opened).exists(), "plaintext copy was left behind")

    with check("pipeline run with encryption writes no plaintext video"):
        out = WORK / "encrypted_run"
        shutil.rmtree(out, ignore_errors=True)
        pipeline(square_video(), out, mode="mode0", encrypt=True, encrypt_password="pw123456")
        enc = list(out.rglob("*.enc"))
        plain = videos_in(out)
        say("encrypted:", [p.name for p in enc], " plaintext left:", [p.name for p in plain])
        expect(enc and not plain, "plaintext video was left next to the encrypted one")

    with check("integrity manifest detects a changed recording"):
        from surveillance.storage import integrity
        folder = WORK / "integrity"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        for i in range(3):
            f = folder / f"clip{i}.mp4"
            f.write_bytes(os.urandom(2000))
            integrity.append_manifest(folder, f)
        before = integrity.verify_manifest(folder)
        say("untouched:", before)
        expect(before["ok"], "clean folder reported as bad")
        with open(folder / "clip1.mp4", "ab") as fh:
            fh.write(b"x")
        after = integrity.verify_manifest(folder)
        say("after editing clip1:", after)
        expect(not after["ok"] and after["bad_files"] == ["clip1.mp4"], "edit not detected")
        r = run([sys.executable, "-m", "surveillance.storage.integrity", "verify", folder], env=child_env())
        expect(r.returncode == 1, "command line verify did not report failure")


# ══════════════════════════════════════════════════════════════════════════
# 6. Storage, search, events
# ══════════════════════════════════════════════════════════════════════════
@section("database", "Database and word search")
def s_database():
    from surveillance.storage import db as dbmod
    from surveillance.storage.db import queries
    path = WORK / "db" / "metadata.db"
    shutil.rmtree(path.parent, ignore_errors=True)
    path.parent.mkdir(parents=True)

    with check("create database, insert, query by type, camera and count"):
        dbmod.initialize_database(path)
        stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
        for cam, kind, rois in (("front", "person", 3), ("front", "vehicle", 9), ("back", "unknown", 0)):
            dbmod.insert_segment(timestamp=stamp, camera_id=cam, target_detected=rois > 0,
                                 roi_count=rois, file_size=1000, duration=60.0,
                                 file_path=f"{cam}_{kind}.mp4", object_type=kind, db_path=path)
        people = queries.query_by_type("person", db_path=path)
        busiest = queries.query_segments_by_target_count(db_path=path, limit=1)
        daily = queries.query_daily_storage_summary(db_path=path)
        say("people:", people)
        say("busiest:", busiest)
        say("daily:", daily)
        expect(len(people) == 1 and len(daily) == 2 and busiest, "query results are wrong")

    with check("plain English search"):
        from surveillance.server.services import nl_query
        for phrase in ("person", "vehicle on front camera", "anything yesterday"):
            out = nl_query.search(phrase, str(path))
            say(repr(phrase), "->", out["count"], "result(s), understood as", out["explain"])
        expect(nl_query.search("person", str(path))["count"] == 1, "'person' should match one clip")


@section("events", "Zones, line crossing, loitering, event log")
def s_events():
    from surveillance.events.track_events import EventEngine

    with check("a box walking across a line raises one crossing"):
        engine = EventEngine(lines=[{"id": "door", "line": [0.5, 0.0, 0.5, 1.0]}])
        events = []
        for i in range(21):
            x = 0.2 + i * 0.03
            events += engine.step([(x, 0.4, x + 0.1, 0.6)], t=i * 0.2, labels=["person"])
        say(events)
        expect([e["kind"] for e in events] == ["line_crossing"] and events[0]["direction"] == "right",
               "expected exactly one rightward crossing")

    with check("standing in a zone raises loitering only after the set time"):
        engine = EventEngine(zones=[{"id": "porch", "rect": [0, 0, 1, 1]}], loiter_s=5, debounce_s=60)
        first = None
        for t in range(12):
            for e in engine.step([(0.4, 0.4, 0.5, 0.6)], t=float(t)):
                first = first or e
        say(first)
        expect(first and first["kind"] == "loitering" and first["t"] >= 5, "wrong loiter timing")

    with check("zones save and load, exclude areas remove motion"):
        from surveillance.events import zones_config
        from surveillance.engine.motion.background_subtraction import ForegroundRegion
        stored = zones_config.save_camera_config(
            "cam9", {"exclude": [[0, 0, 0.5, 1]],
                     "zones": [{"id": "porch", "rect": [0.5, 0, 1, 1]}]})
        say("stored:", stored)
        loaded = zones_config.load_camera_config("cam9")
        expect(loaded == stored, "did not round trip")
        rects = loaded["exclude"]
        expect(rects, f"exclude area was not saved: {loaded}")
        left = ForegroundRegion(50, 50, 40, 40, 1600)
        right = ForegroundRegion(500, 50, 40, 40, 1600)
        kept = zones_config.filter_regions([left, right], rects, W, H)
        say("kept:", [r.to_tuple() for r in kept])
        expect(len(kept) == 1 and kept[0].x == 500, "exclude area had no effect")

    with check("event log append and read back"):
        from surveillance.events import event_log
        folder = WORK / "eventlog"
        folder.mkdir(exist_ok=True)
        event_log.append_events(folder, [{"kind": "loitering", "t": 1.0, "label": "person"}], "cam9")
        got = event_log.read_recent(folder)
        say(got)
        expect(got and got[-1]["kind"] == "loitering", "event not stored")


@section("files", "Watch folder, retention, timelapse, compressed index, safety helpers")
def s_files():
    with check("watch folder picks up a new video once, not twice"):
        from surveillance.engine.watchfolder import scan_and_ingest
        watch, out = WORK / "watch_in", WORK / "watch_out"
        for d in (watch, out):
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True)
        shutil.copy2(square_video(), watch / "dropped.mp4")
        first = scan_and_ingest(watch, str(out))
        second = scan_and_ingest(watch, str(out))
        say("first scan ingested", first, "; second scan ingested", second, "; output:", videos_in(out))
        expect(first == 1 and second == 0 and videos_in(out), "watch folder behaviour wrong")

    with check("retention deletes only old compressed files"):
        from surveillance.server.services import retention
        from surveillance.storage import compressed_index as cidx
        base = WORK / "retention"
        shutil.rmtree(base, ignore_errors=True)
        comp = cidx.compressed_subdir(base)
        old, new, outside = comp / "old.mp4", comp / "new.mp4", base / "my_original.mp4"
        for f in (old, new, outside):
            f.write_bytes(b"0" * 1000)
        long_ago = time.time() - 40 * 86400
        for f in (old, outside):
            os.utime(f, (long_ago, long_ago))
        os.utime(new, (time.time() - 3600, time.time() - 3600))
        summary = retention.purge_once(str(base), {"enabled": True, "max_age_days": 30, "max_total_gb": 0})
        say(summary)
        say("old exists:", old.exists(), " new exists:", new.exists(), " original exists:", outside.exists())
        expect(not old.exists() and new.exists() and outside.exists(), "wrong files were deleted")

    with check("timelapse is 8 times shorter"):
        from surveillance.media.timelapse import make_timelapse
        out = WORK / "timelapse.mp4"
        ok, detail = make_timelapse(square_video(), out, speed=8)
        expect(ok, detail)
        before, after = probe(square_video()), probe(out)
        say(f"{before['duration']:.2f}s -> {after['duration']:.2f}s")
        expect(abs(after["duration"] - before["duration"] / 8) < 0.5, "wrong length")

    with check("compressed index remembers what was already done"):
        from surveillance.storage import compressed_index as cidx
        src, out = square_video(), WORK / "timelapse.mp4"
        cidx.record(src, out, mode="mode0", index_path=WORK / "index.json")
        say(cidx.lookup(src, index_path=WORK / "index.json"))
        expect(cidx.is_compressed(src, index_path=WORK / "index.json"), "not remembered")

    with check("update version comparison"):
        from surveillance.telemetry.version import is_newer
        expect(is_newer("4.2.0", "4.1.0") and not is_newer("4.1.0", "4.1.0")
               and not is_newer("4.0.9", "4.1.0"), "version ordering is wrong")
        say("4.2.0 is newer than 4.1.0, and 4.0.9 is not")

    with check("camera passwords are removed from log text"):
        from surveillance.telemetry.redact import scrub_url_credentials
        clean = scrub_url_credentials("open rtsp://admin:SuperSecret@10.0.0.5/stream failed")
        say(clean)
        expect("SuperSecret" not in clean, "password still visible")

    with check("unsafe camera addresses are refused"):
        from surveillance.server.security.path_safety import is_safe_input_source
        for bad in ("file:///etc/passwd", "http://169.254.169.254/latest", "\\\\server\\share\\a.mp4",
                    "ftp://example.com/a.mp4"):
            ok, why = is_safe_input_source(bad)
            say(bad, "->", "allowed" if ok else "refused: " + why)
            expect(not ok, f"{bad} was allowed")
        expect(is_safe_input_source("rtsp://192.168.1.20:554/stream1")[0], "a normal LAN camera was refused")


# ══════════════════════════════════════════════════════════════════════════
# 7. Demo videos
# ══════════════════════════════════════════════════════════════════════════
@section("demo", "Demo mode and split screen")
def s_demo():
    with check("demo renders all four modes and a split screen"):
        from surveillance.demo.run_demo import run_all_demos
        root = WORK / "demo"
        shutil.rmtree(root, ignore_errors=True)
        run_all_demos(input_path=str(real_clip()), output_root=str(root), camera_id="demo",
                      modes=["mode0", "mode1", "mode2", "mode3"], views=["standard"])
        rendered = sorted(root.glob("demo_comp*/*.mp4"))
        for f in rendered:
            say(f.name, probe(f))
        expect(any("split" in f.name for f in rendered), "no split screen video")
        expect(len(rendered) >= 5, "expected four mode videos plus the split screen")


# ══════════════════════════════════════════════════════════════════════════
# 8. Plate reader and enhancement
# ══════════════════════════════════════════════════════════════════════════
def plate_video() -> Path:
    path = MEDIA / "plate_ABC1234.mp4"
    if path.exists():
        return path
    frame = np.full((H, W, 3), 60, np.uint8)
    cv2.rectangle(frame, (170, 130), (470, 230), (245, 245, 245), -1)
    cv2.putText(frame, "ABC1234", (188, 205), cv2.FONT_HERSHEY_SIMPLEX, 2.2, (15, 15, 15), 6)
    png = MEDIA / "plate.png"
    cv2.imwrite(str(png), frame)
    r = subprocess.run([ffmpeg_tool("ffmpeg"), "-y", "-v", "error", "-loop", "1", "-i", str(png),
                        "-t", "2", "-r", "10", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)])
    expect(r.returncode == 0, "could not build the plate video")
    return path


@section("plates", "Licence plate reader and enhancement benchmark")
def s_plates():
    from surveillance.engine.enhancement.plate_reader import PlateReader
    with check("plate reader reads a drawn plate ABC1234"):
        reader = PlateReader()
        say(reader.status())
        if not reader.ocr_available:
            raise Skip("no OCR backend installed (scripts/dev/install_plates.ps1)")
        result = reader.read_plates_from_video(plate_video(), sample_every_n_frames=5,
                                               roi_boxes=[(170, 130, 300, 100)])
        data = result.to_dict()
        say(json.dumps(data)[:600])
        text = json.dumps(data).upper().replace(" ", "").replace("-", "")
        expect("ABC1234" in text, "did not read ABC1234")

    with check("enhancement benchmark measures sharpness"):
        from surveillance.engine.enhancement.enhancement_benchmark import benchmark_enhancement
        res = benchmark_enhancement(plate_video(), roi_box=(170, 130, 300, 100),
                                    sample_every_n_frames=5, max_frames=4)
        say(json.dumps(res.to_dict())[:600])

    with check("AI super-resolution (Real-ESRGAN)"):
        from surveillance.engine.enhancement.enhancer import Enhancer
        enh = Enhancer()
        say("backend:", enh.backend, " device:", enh.device)
        if "bicubic" in str(enh.backend).lower():
            raise Skip("Real-ESRGAN weights or package not installed, only bicubic is available")
        big = enh.upscale_frame(np.zeros((48, 64, 3), np.uint8))
        say("64x48 ->", big.shape[1], "x", big.shape[0])
        expect(big.shape[1] > 64, "not upscaled")


# ══════════════════════════════════════════════════════════════════════════
# 9. The web server: real HTTP requests to every route
# ══════════════════════════════════════════════════════════════════════════
class Response:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body

    def json(self):
        return json.loads(self.body or b"{}")


class Client:
    def __init__(self, base: str, headers: dict | None = None):
        self.base, self.headers = base, headers or {}

    def request(self, method, path, body=None, raw=None, headers=None, expect_status=None,
                quiet=False, timeout=300):
        head = dict(self.headers)
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            head["Content-Type"] = "application/json"
        head.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=head)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                res = Response(r.status, r.headers, r.read())
        except urllib.error.HTTPError as e:
            res = Response(e.code, e.headers, e.read())
        if not quiet:
            kind = res.headers.get("Content-Type", "")
            shown = res.body[:300].decode("utf-8", "replace").replace("\n", " ")
            if "image" in kind or "video" in kind:
                shown = f"<{len(res.body):,} bytes of {kind}>"
            say(method, path[:110], "->", res.status, shown)
        if expect_status is None:
            expect(res.status < 400, f"{method} {path} returned {res.status}")
        else:
            wanted = expect_status if isinstance(expect_status, (tuple, list)) else (expect_status,)
            expect(res.status in wanted, f"{method} {path} returned {res.status}, expected {wanted}")
        return res

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, **kw):
        if body is None and "raw" not in kw:
            body = {}
        return self.request("POST", path, body=body, **kw)


HIT: set = set()
_SERVER: dict = {}


def server() -> Client:
    """Start the real Flask app on a real local port, once."""
    if "library" in _SERVER:
        return _SERVER["client"]
    from werkzeug.serving import WSGIRequestHandler, make_server
    from surveillance.server.app import app, create_app
    from flask import request

    @app.after_request
    def _record(response):
        if request.url_rule is not None:
            HIT.add((request.method, request.url_rule.rule))
        return response

    class Quiet(WSGIRequestHandler):
        def log(self, *args, **kwargs):
            pass

    create_app()
    srv = make_server("127.0.0.1", 0, app, threaded=True, request_handler=Quiet)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    c = Client(base)
    _SERVER.update(client=c, app=app, srv=srv)
    say("SVCS server listening on", base)
    out = WORK / "server_output"
    library = WORK / "library"
    out.mkdir(parents=True, exist_ok=True)
    library.mkdir(parents=True, exist_ok=True)
    c.post("/api/setup/choose", {"output_dir": str(out)})
    c.post("/api/library/folder", {"folder": str(library)})
    _SERVER.update(out=out, library=library)
    return c


def wait_for(fn, seconds: float, what: str):
    end = time.time() + seconds
    while time.time() < end:
        last = fn()
        if last:
            return last
        time.sleep(0.5)
    raise AssertionError(f"timed out after {seconds:.0f}s waiting for {what}")


@section("http_basics", "Server: dashboard, setup, status, system")
def s_http_basics():
    with check("dashboard page and every script and style it loads"):
        import re
        c = server()
        page = c.get("/", quiet=True).body.decode()
        expect("<html" in page.lower(), "not an HTML page")
        assets = sorted(set(re.findall(r'(?:src|href)="(/static/[^"]+)"', page)))
        for a in assets:
            r = c.get(a.replace("&amp;", "&"), quiet=True)
            expect(r.body, f"{a} is empty")
        say(f"page is {len(page):,} characters; {len(assets)} static files all loaded")
        expect(assets, "no static files referenced")
    with check("setup, capabilities, status"):
        c = server()
        state = c.get("/api/setup/state").json()
        expect(state["setup_complete"], "setup not marked complete")
        for path in ("/api/setup/destinations", "/api/setup/dependencies", "/api/capabilities",
                     "/api/status", "/api/jobs/recent", "/api/upload/folder", "/api/upload/arrivals"):
            c.get(path)
    with check("system, GPU and network numbers"):
        c = server()
        for path in ("/api/system_metrics", "/api/gpu_info", "/api/network_info"):
            c.get(path)
    with check("live log stream"):
        c = server()
        stream = urllib.request.urlopen(c.base + "/api/logs", timeout=30)
        first = stream.read1(300)
        stream.close()
        say("first bytes:", first[:200])
        expect(first, "no log data")
    with check("usage statistics are off until you say yes"):
        c = server()
        before = c.get("/api/usage_stats").json()
        say("before consent:", before)
        expect(not before.get("enabled") and not before.get("consent"), "stats were on by default")
        c.post("/api/usage_stats/consent", {"consent": True})
        c.get("/api/usage_stats")
        c.post("/api/usage_stats/consent", {"consent": False})
    with check("update check (asks GitHub; nothing is downloaded or installed)"):
        c = server()
        c.get("/api/setup/update_check")
        c.get("/api/update/status")
    with check("update install is refused when nothing was downloaded"):
        server().post("/api/update/install", expect_status=(400, 403, 409, 500))


@section("http_record", "Server: run a compression job and read the results")
def s_http_record():
    with check("start a job through /api/start and wait for it to finish"):
        c = server()
        res = c.post("/api/start", {"input_source": str(square_video()), "camera_id": "web",
                                    "mode": "mode0", "object_filter": False,
                                    "output_dir": str(_SERVER["out"])}).json()
        expect(res.get("ok"), "job did not start")
        status = wait_for(lambda: (lambda s: s if not s["running"] else None)(
            c.get("/api/status", quiet=True).json()), 240, "the job to finish")
        say("frames:", status.get("frame_count"), " error:", status.get("error"))
        expect(not status.get("error") and videos_in(_SERVER["out"]), "job produced nothing")
    with check("stop with nothing running is refused"):
        server().post("/api/stop", expect_status=409)
    with check("segment list, playback with seeking, storage totals"):
        c = server()
        segs = c.get("/api/segments").json()["segments"]
        expect(segs, "no segments listed")
        url = segs[0]["playable_url"]
        full = c.get(url, quiet=True)
        part = c.get(url, headers={"Range": "bytes=0-99"}, expect_status=206, quiet=True)
        say(f"full file {len(full.body):,} bytes, range request returned {len(part.body)} bytes")
        expect(len(part.body) == 100 and part.body == full.body[:100], "range is wrong")
        c.get("/api/storage")
        c.get("/api/scan_videos")
        c.get("/api/media_debug?path=" + quote(segs[0]["file_path"]))
    with check("search and report endpoints"):
        c = server()
        for path in ("/api/query_segments?object_type=unknown", "/api/nl_search?q=person",
                     "/api/daily_summary", "/api/busiest", "/api/detections_by_hour",
                     "/api/events/recent", "/api/savings"):
            c.get(path)
    with check("segment length plan"):
        c = server()
        c.get("/api/segment-plan")
        c.get("/api/segment-plan?path=" + quote(videos_in(_SERVER["out"])[0].as_posix()))
    with check("hide one segment, clean up missing, clear the table (files stay)"):
        c = server()
        segs = c.get("/api/segments", quiet=True).json()["segments"]
        before = len(videos_in(_SERVER["out"]))
        c.post("/api/segments/hide_one", {"file_path": segs[0]["file_path"]})
        c.post("/api/segments/cleanup_missing")
        c.post("/api/segments/clear")
        expect(c.get("/api/segments", quiet=True).json()["segments"] == [], "table not cleared")
        expect(len(videos_in(_SERVER["out"])) == before, "clearing the table deleted files")
    with check("paths outside your media folders are refused"):
        outside = "C:\\Windows" if os.name == "nt" else "/etc"
        c = server()
        c.post("/api/open_folder", {"path": outside}, expect_status=403)
        c.get("/api/media?path=" + quote(outside + "/hosts.mp4"), expect_status=(403, 404))
        c.get("/media/pyproject.toml", expect_status=404)


@section("http_library", "Server: uploads, library, trash, timelapse, detection")
def s_http_library():
    def upload_multipart(c, name, payload):
        boundary = uuid.uuid4().hex
        raw = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
               f"Content-Type: video/mp4\r\n\r\n").encode() + payload + f"\r\n--{boundary}--\r\n".encode()
        return c.request("POST", "/api/upload", raw=raw,
                         headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})

    with check("single file upload arrives byte for byte"):
        c = server()
        payload = square_video().read_bytes()
        res = upload_multipart(c, "from_browser.mp4", payload).json()
        expect(sha256(Path(res["path"])) == hashlib.sha256(payload).hexdigest(), "upload differs")

    with check("chunked, resumable upload (how the phone sends)"):
        c = server()
        payload = square_video().read_bytes()
        begin = c.post("/api/upload/begin", {"name": "from_phone.mp4", "size": len(payload)}).json()
        uid, half = begin["upload_id"], len(payload) // 2
        chunk = {"Content-Type": "application/octet-stream"}
        c.post(f"/api/upload/chunk?upload_id={uid}&offset=0", raw=payload[:half], headers=chunk)
        c.get(f"/api/upload/status?upload_id={uid}")
        c.post(f"/api/upload/chunk?upload_id={uid}&offset=0", raw=payload[:half], headers=chunk,
               expect_status=409)
        c.post(f"/api/upload/chunk?upload_id={uid}&offset={half}", raw=payload[half:], headers=chunk)
        done = c.post("/api/upload/finish", {"upload_id": uid,
                                             "sha256": hashlib.sha256(payload).hexdigest()}).json()
        expect(Path(done["path"]).read_bytes() == payload, "upload differs")

    with check("uploads that are not videos are refused"):
        c = server()
        c.post("/api/upload/begin", {"name": "virus.exe", "size": 10}, expect_status=400)
        bad = c.post("/api/upload/begin", {"name": "fake.mp4", "size": 11}).json()
        c.post(f"/api/upload/chunk?upload_id={bad['upload_id']}&offset=0", raw=b"hello world",
               headers={"Content-Type": "application/octet-stream"})
        c.post("/api/upload/finish", {"upload_id": bad["upload_id"],
                                      "sha256": hashlib.sha256(b"hello world").hexdigest()},
               expect_status=400)

    with check("upload size limit can be read and changed"):
        c = server()
        c.get("/api/upload/limit")
        c.post("/api/upload/limit", {"max_upload_gb": 5})
        c.post("/api/upload/limit", {"max_upload_gb": -1}, expect_status=400)

    with check("library list, search, sort, details, thumbnail, playback"):
        c = server()
        lib = _SERVER["library"]
        for name in ("alpha.mp4", "beta.mp4"):
            shutil.copy2(square_video(), lib / name)
        listing = c.get("/api/library/videos?refresh=1&sort=name&order=asc").json()
        expect([v["name"] for v in listing["videos"]] == ["alpha.mp4", "beta.mp4"], "wrong listing")
        found = c.get("/api/library/videos?q=bet", quiet=True).json()
        expect(found["total"] == 1, "search by name failed")
        q = urlencode({"path": str(lib / "alpha.mp4"), "folder": str(lib)})
        meta = c.get("/api/library/meta?" + q).json()
        expect(meta.get("width") == str(W), "wrong video details")
        thumb = c.get("/api/library/thumb?" + q).body
        (WORK / "thumbnail.jpg").write_bytes(thumb)
        expect(thumb[:2] == b"\xff\xd8", "thumbnail is not a JPEG")
        c.get("/api/library/file?" + q, quiet=True)
        c.get("/api/library/boxes?" + q, expect_status=(200, 204))
        c.get("/api/library/list_dirs?path=" + quote(str(lib)))
        c.post("/api/library/compress", {"path": str(lib / "alpha.mp4"), "folder": str(lib)})

    with check("delete goes to trash, restore brings it back, purge removes it"):
        c = server()
        lib = _SERVER["library"]
        target = str(lib / "beta.mp4")
        moved = c.post("/api/library/delete", {"paths": [target], "folder": str(lib)}).json()["moved"]
        expect(not Path(target).exists() and Path(moved[0]["trash"]).exists(), "not in trash")
        c.get("/api/library/trash?folder=" + quote(str(lib)))
        c.post("/api/library/trash/restore", {"paths": [moved[0]["trash"]], "folder": str(lib)})
        expect(Path(target).exists(), "not restored")
        moved = c.post("/api/library/delete", {"paths": [target], "folder": str(lib)}).json()["moved"]
        c.post("/api/library/trash/purge", {"paths": [moved[0]["trash"]], "folder": str(lib)},
               expect_status=400)
        c.post("/api/library/trash/purge", {"paths": [moved[0]["trash"]], "folder": str(lib),
                                            "confirm": True})
        expect(not Path(moved[0]["trash"]).exists(), "not purged")

    with check("timelapse button and auto preset detection"):
        c = server()
        clip = str(_SERVER["library"] / "alpha.mp4")
        res = c.post("/api/timelapse", {"path": clip, "speed": 4}).json()
        say(probe(Path(res["path"])))
        c.post("/api/detect_content", {"path": clip})


@section("http_crypto", "Server: keys, encrypt, decrypt")
def s_http_crypto():
    with check("make a key, encrypt a clip, download it decrypted"):
        c = server()
        clip = _SERVER["out"] / "to_encrypt.mp4"
        shutil.copy2(square_video(), clip)
        key = c.post("/api/keygen", {"filename": "test.key"}).json()
        expect(Path(key["path"]).stat().st_size == 32, "key is not 256 bit")
        c.post("/api/keygen", {"filename": "test.key"}, expect_status=409)
        enc = c.post("/api/encrypt", {"file_path": str(clip), "key_file": key["path"]}).json()
        expect(b"ftyp" not in Path(enc["enc_path"]).read_bytes()[:64], "not encrypted")
        plain = c.post("/api/decrypt", {"file_path": enc["enc_path"], "key_file": key["path"]},
                       quiet=True)
        say(f"decrypt returned {len(plain.body):,} bytes")
        expect(hashlib.sha256(plain.body).hexdigest() == sha256(clip), "decrypted bytes differ")
        leftovers = list(Path(enc["enc_path"]).parent.rglob(".svcs-dec-*"))
        expect(not leftovers, f"plaintext left on disk: {leftovers}")
        c.post("/api/decrypt", {"file_path": enc["enc_path"], "password": "wrong"}, expect_status=403)
        folder = quote(str(_SERVER["out"]))
        listed = c.get("/api/library/encrypted?folder=" + folder).json()
        expect(listed["count"] >= 1, "encrypted clip not listed")
        c.get("/api/library/enc_file?path=" + quote(enc["enc_path"]) + "&folder=" + folder, quiet=True)


@section("http_automation", "Server: auto compress, security cam, retention, config, zones, demo")
def s_http_automation():
    watch = WORK / "server_output" / "watched"

    with check("auto compress: scan now compresses a dropped file"):
        c = server()
        watch.mkdir(parents=True, exist_ok=True)
        shutil.copy2(square_video(), watch / "incoming.mp4")
        time.sleep(2)
        res = c.post("/api/autocompress/scan_now", {"folder": str(watch), "mode": "mode0"}).json()
        expect(res["compressed"] == 1, "file was not compressed")
    with check("auto compress: start, status, stop"):
        c = server()
        c.post("/api/autocompress/start", {"folder": str(watch), "poll_interval": 2})
        c.get("/api/autocompress/status")
        c.post("/api/autocompress/stop")
    with check("security cam settings and receiving switch"):
        c = server()
        c.get("/api/security-cam")
        time.sleep(3)
        c.post("/api/security-cam", {"segment_seconds": 60, "mode": "mode1", "enabled": True})
        c.post("/api/security-cam", {"enabled": False})
        c.post("/api/security-cam", {"segment_seconds": 7}, expect_status=400)
    with check("retention policy and purge now"):
        c = server()
        c.get("/api/retention")
        c.post("/api/retention", {"enabled": True, "max_age_days": 30, "max_total_gb": 0})
        c.post("/api/retention/purge_now")
        c.post("/api/retention", {"enabled": False})
    with check("presets, export settings, import them back"):
        c = server()
        c.get("/api/presets", quiet=True)
        exported = c.get("/api/config/export").json()
        exported["mode"] = "mode2"
        got = c.post("/api/config/import", exported).json()
        expect(got["config"]["mode"] == "mode2", "import lost the mode")
        c.post("/api/config/import", {"mode": "mode0"}, expect_status=400)
        c.get("/api/gdrive/detect")
    with check("zones saved and camera still frame"):
        c = server()
        c.post("/api/zones", {"camera_id": "web",
                              "exclude": [[0, 0, 0.2, 0.2]]})
        saved = c.get("/api/zones?camera_id=web")
        expect(b"0.2" in saved.body, "exclude area was not saved")
        frame = c.get("/api/zones/frame?camera_id=web").body
        expect(frame[:2] == b"\xff\xd8", "not a JPEG")
        c.get("/api/zones?camera_id=../x", expect_status=400)
    with check("demo from the dashboard, status and history"):
        c = server()
        demo_clip = _SERVER["out"] / "demo_people.mp4"
        shutil.copy2(real_clip(), demo_clip)
        c.post("/api/demo", {"input_path": str(demo_clip), "output_root": str(_SERVER["out"]),
                             "modes": ["mode0", "mode2"], "camera_id": "webdemo"})
        state = wait_for(lambda: (lambda s: s if not s["running"] else None)(
            c.get("/api/demo/status", quiet=True).json()), 400, "the demo")
        say("error:", state.get("error"))
        runs = c.get("/api/demo/history").json()
        c.get("/api/demo/search_debug", quiet=True)
        expect(not state.get("error"), "demo failed: " + str(state.get("error"))[:200])
        expect(runs and runs[0]["split_screen"], "demo not in history")


class Receiver(BaseHTTPRequestHandler):
    """Plays the part of ntfy / your webhook server, and keeps what it gets."""
    got: list = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        Receiver.got.append((self.path, dict(self.headers), body))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


@section("http_alerts", "Server: phone pairing, push alerts, webhook")
def s_http_alerts():
    receiver = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    threading.Thread(target=receiver.serve_forever, daemon=True).start()
    hook = f"http://127.0.0.1:{receiver.server_port}"

    with check("pair a device: mint, list, rename, revoke the token"):
        c = server()
        minted = c.post("/api/auth/tokens", {"label": "test phone", "ttl_days": 1}).json()
        say("token id", minted["id"], "expires", minted["expires_at"])
        c.get("/api/auth/tokens")
        c.request("PATCH", f"/api/auth/tokens/{minted['id']}", body={"label": "renamed"})
        c.request("DELETE", f"/api/auth/tokens/{minted['id']}")
        c.request("DELETE", f"/api/auth/tokens/{minted['id']}", expect_status=404)
        c.post("/api/auth/tokens/revoke_all")

    with check("phone push endpoint refuses anyone who is not a paired device"):
        c = server()
        c.get("/api/push/endpoint", expect_status=403)
        c.request("PUT", "/api/push/endpoint", body={"endpoint": hook}, expect_status=403)
        c.request("DELETE", "/api/push/endpoint", expect_status=403)
        say("the working path, with a real device token, is in the 'launch' section")

    with check("push alert really arrives at the receiver"):
        c = server()
        c.get("/api/push/config")
        c.post("/api/push/config", {"enabled": True, "topic_url": hook + "/svcs", "on_jobs": True,
                                    "on_events": True})
        before = len(Receiver.got)
        res = c.post("/api/push/test").json()
        expect(res["ok"] and len(Receiver.got) > before, "nothing arrived")
        path, _head, body = Receiver.got[-1]
        say("receiver got", path, body[:200])
        c.post("/api/push/config", {"enabled": False})

    with check("webhook arrives and its signature verifies"):
        c = server()
        c.post("/api/webhook/config", {"enabled": True, "url": hook + "/hook", "secret": "s3cret",
                                       "on_jobs": True, "on_events": True})
        c.get("/api/webhook/config")
        before = len(Receiver.got)
        res = c.post("/api/webhook/test").json()
        expect(res["ok"] and len(Receiver.got) > before, "nothing arrived")
        _path, head, body = Receiver.got[-1]
        signature = {k.lower(): v for k, v in head.items()}["x-svcs-signature"]
        mine = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
        say("body:", body[:200])
        say("their signature:", signature)
        say("my signature:   ", mine)
        expect(hmac.compare_digest(signature, mine), "signature mismatch")
        c.post("/api/webhook/config", {"enabled": False})

    with check("cloud metadata address is refused as a webhook"):
        server().post("/api/webhook/config", {"url": "http://169.254.169.254/x"}, expect_status=400)


# Run by other people, so any of them can be offline. That is a SKIP, not a FAIL.
PUBLIC_RTSP = [
    "rtsp://wowzaec2demo.streamlock.net/vod/mp4:BigBuckBunny_115k.mp4",
    "rtsp://rtsp.stream/pattern",
    "rtsp://freja.hiof.no:1935/rtplive/_definst_/hessdalen03.stream",
]


def rtsp_offline_reason(url: str) -> str | None:
    """None if ffprobe can see video there, otherwise why not."""
    try:
        r = subprocess.run([ffmpeg_tool("ffprobe"), "-v", "error", "-rtsp_transport", "tcp",
                            "-select_streams", "v:0", "-show_entries", "stream=codec_name,width,height",
                            "-of", "csv=p=0", url], capture_output=True, text=True, timeout=25)
    except subprocess.TimeoutExpired:
        return "no answer within 25 seconds"
    if r.returncode != 0 or not r.stdout.strip():
        return (r.stderr.strip().splitlines() or ["no video stream"])[-1][:150]
    say("stream found:", url, r.stdout.strip())
    return None


def record_from_rtsp(c: "Client", url: str, label: str):
    """Start a real job on a live stream, let it run, press Stop, check the recording."""
    out = _SERVER["out"] / f"rtsp_{uuid.uuid4().hex[:8]}"
    c.post("/api/start", {"input_source": url, "camera_id": "rtspcam", "mode": "mode0",
                          "object_filter": False, "output_dir": str(out)})
    time.sleep(20)
    c.post("/api/stop", expect_status=(200, 409))
    status = wait_for(lambda: (lambda x: x if not x["running"] else None)(
        c.get("/api/status", quiet=True).json()), 120, "the recording to stop")
    say(label + ": frames", status.get("frame_count"), " error:", status.get("error"))
    files = videos_in(out)
    expect(files, f"nothing was recorded from {url}")
    infos = [probe(f) for f in files]
    for f, info in zip(files, infos):
        say(f.name, info)
    expect(sum(i["frames"] for i in infos) > 30, "the recording is almost empty")


@section("http_streaming", "Server: live HLS stream, RTSP, camera tools")
def s_http_streaming():
    with check("HLS live stream: start, playlist, a video segment, latency, stop"):
        c = server()
        live = WORK / "server_output" / "live_source.mp4"
        make_square_video(live, frames=1500)
        res = c.post("/api/hls/start", {"input_source": str(live), "camera_id": "hlscam",
                                        "output_dir": str(_SERVER["out"])}).json()
        try:
            def segments():
                r = c.get(res["playlist_url"], expect_status=(200, 404), quiet=True)
                names = [ln for ln in r.body.decode("utf-8", "replace").splitlines() if ".ts" in ln]
                return names if r.status == 200 and names else None
            names = wait_for(segments, 90, "the first HLS segment")
            leaf = Path(names[0].split("?")[0]).name
            seg = c.get(f"/api/hls/hlscam/{leaf}", quiet=True)
            say("segment", leaf, f"{len(seg.body):,} bytes")
            expect(seg.body[:1] == b"\x47", "not an MPEG-TS segment")
            c.get("/api/hls/status")
            c.get("/api/hls/latency")
        finally:
            c.post("/api/hls/stop", expect_status=(200, 409))

    with check("RTSP server: push a file and read it back"):
        c = server()
        status = c.get("/api/rtsp/status").json()
        if not status.get("binary_present"):
            if not ARGS.download:
                c.post("/api/rtsp/start", expect_status=409)
                c.post("/api/rtsp/stop_push")
                c.post("/api/rtsp/stop")
                c.post("/api/rtsp/push", {}, expect_status=400)
                raise Skip("MediaMTX is not in the sandbox (run with --download)")
            c.post("/api/rtsp/download")
            wait_for(lambda: c.get("/api/rtsp/status", quiet=True).json().get("binary_present"),
                     300, "MediaMTX download")
        def started():          # 409 while the download is still being unpacked
            return c.post("/api/rtsp/start", expect_status=(200, 409), quiet=True).status == 200
        wait_for(started, 60, "the RTSP server to start")
        try:
            time.sleep(2)
            if not c.get("/api/rtsp/status").json().get("server_running"):
                from surveillance.storage import paths
                tools = paths.data_dir() / "tools" / "mediamtx"
                binary = tools / ("mediamtx.exe" if os.name == "nt" else "mediamtx")
                with contextlib.suppress(OSError, subprocess.SubprocessError):
                    r = run([binary, tools / "svcs-mediamtx.yml"], timeout=5, cwd=tools)
                    tail(r.stdout + r.stderr)
                raise AssertionError("/api/rtsp/start said ok, but the RTSP server exited right away")
            clip = _SERVER["out"] / "rtsp_source.mp4"
            make_square_video(clip, frames=750)
            url = c.post("/api/rtsp/push", {"video_path": str(clip),
                                            "stream_name": "test"}).json()["rtsp_url"]
            time.sleep(3)
            shot = WORK / "rtsp_frame.jpg"
            run([ffmpeg_tool("ffmpeg"), "-y", "-v", "error", "-rtsp_transport", "tcp", "-i", url,
                 "-frames:v", "1", shot], timeout=60)
            expect(shot.is_file() and shot.stat().st_size > 0, "no frame came back over RTSP")
            record_from_rtsp(c, url, "SVCS records from its own RTSP stream")
        finally:
            c.post("/api/rtsp/stop_push")
            c.post("/api/rtsp/stop")

    public = ARGS.rtsp_url or PUBLIC_RTSP
    with check("SVCS records from a public RTSP stream on the internet"):
        c = server()
        tried = []
        for url in public:
            why = rtsp_offline_reason(url)
            if why is None:
                record_from_rtsp(c, url, "public stream")
                break
            say("not reachable:", url, "-", why)
            tried.append(url)
        else:
            raise Skip(f"none of {len(tried)} public stream(s) answered, they are offline or your "
                       "network blocks RTSP (try --rtsp-url rtsp://your-camera)")

    with check("camera tools: ONVIF search and RTSP address builder"):
        c = server()
        found = c.get("/api/cameras/discover?timeout=2").json()
        say(found["count"], "camera(s) answered on this network")
        url = c.post("/api/cameras/rtsp_url", {"host": "192.168.1.50", "username": "admin",
                                               "password": "p@ss"}).json()["rtsp_url"]
        expect(url.startswith("rtsp://admin:p%40ss@192.168.1.50"), "password not escaped")
        c.post("/api/cameras/rtsp_url", {}, expect_status=400)


@section("http_ai", "Server: plates, vehicles, visual search, deep search")
def s_http_ai():
    with check("enhancement benchmark route"):
        c = server()
        clip = _SERVER["out"] / "plate.mp4"
        shutil.copy2(plate_video(), clip)
        c.post("/api/enhance/benchmark", {"file_path": str(clip), "roi_box": [170, 130, 300, 100],
                                          "max_frames": 3})

    with check("plate reader route"):
        c = server()
        status = c.get("/api/enhance/plates/status").json()
        clip = _SERVER["out"] / "plate.mp4"
        res = c.post("/api/enhance/plates", {"file_path": str(clip), "max_frames": 4},
                     expect_status=(200, 500))
        if not status.get("ocr_available"):
            raise Skip("no OCR backend is installed, so no plate was read")
        expect(res.status == 200, "plate reading failed")

    with check("known vehicles: list, add, scan, remove"):
        c = server()
        c.get("/api/vehicles")
        c.post("/api/vehicles/known", {"plate": "ABC1234", "name": "My car"}, expect_status=(200, 409))
        c.post("/api/vehicles/scan", expect_status=(202, 409))
        c.request("DELETE", "/api/vehicles/known/ABC1234", expect_status=(200, 409))

    with check("visual search and deep search answer before and after setup"):
        c = server()
        c.get("/api/visual_search/status")
        c.get("/api/deep_search/status")
        c.get("/api/deep_search")
        c.get("/api/visual_search", expect_status=400)
        c.get("/api/visual_search/thumb?id=1", expect_status=(200, 404))
        c.get("/api/deep_search/thumb?id=1", expect_status=(200, 404))
        c.post("/api/deep_search/cancel")
        c.post("/api/deep_search/forget", {"video": "x"}, expect_status=404)

    def need_models():
        from surveillance.engine.search import model_files
        if model_files.installed():
            server().post("/api/visual_search/setup", expect_status=(202, 409))
            return
        if not ARGS.download:
            from surveillance.server.services import deep_search
            c = server()
            c.post("/api/visual_search/index", expect_status=409)
            if not deep_search.installed():
                c.post("/api/deep_search/scan", {"path": "x.mp4"}, expect_status=409)
            raise Skip("AI search models not downloaded (run with --download)")
        server().post("/api/visual_search/setup", expect_status=(202, 409))
        wait_for(model_files.installed, 1800, "model download")

    def people_clip():
        clip = _SERVER["out"] / "people.mp4"
        shutil.copy2(real_clip(), clip)
        return clip

    with check("visual search: index footage and search by words"):
        c = server()
        need_models()
        clip = people_clip()
        from surveillance.storage.db import initialize_database, insert_segment
        db = _SERVER["out"] / "metadata.db"
        initialize_database(db)
        insert_segment(timestamp=datetime.utcnow().strftime("%Y%m%dT%H%M%SZ"), camera_id="web",
                       target_detected=True, roi_count=1, file_size=clip.stat().st_size,
                       duration=8.0, file_path=clip.name, db_path=db)
        c.post("/api/visual_search/index", expect_status=(202, 409))

        def results():
            return c.get("/api/visual_search?q=" + quote("people walking"), quiet=True).json().get("count")
        wait_for(results, 900, "the index to return something for 'people walking'")
        c.get("/api/visual_search?q=" + quote("people walking"))

    with check("deep search: scan a video and find a person"):
        c = server()
        need_models()
        c.post("/api/deep_search/setup", expect_status=(202, 409))
        from surveillance.server.services import deep_search
        wait_for(deep_search.installed, 900, "detector download")
        clip = people_clip()
        c.post("/api/deep_search/scan", {"path": str(clip)}, expect_status=202)
        res = wait_for(lambda: c.get("/api/deep_search?kind=person", quiet=True).json().get("results"),
                       900, "a person to be found")
        say(len(res), "person result(s), first:", str(res[0])[:200])


@section("routes_left", "Every route that exists was called")
def s_routes_left():
    with check("factory reset returns to first run (sandbox only)"):
        res = server().post("/api/setup/reset").json()
        expect(res["setup_complete"] is False, "still set up")

    with check("list any route the sections above never reached"):
        if ARGS.only:
            raise Skip("only meaningful on a full run")
        app = _SERVER["app"]
        every = {(m, r.rule) for r in app.url_map.iter_rules() if r.endpoint != "static"
                 for m in r.methods - {"HEAD", "OPTIONS"}}
        missed = sorted(every - HIT)
        say(f"{len(every - set(missed))} of {len(every)} method+route pairs were called")
        for m, rule in missed:
            say("not called:", m, rule)
        on_purpose = {
            ("POST", "/api/update/download"): "would download the whole installer",
            ("GET", "/api/browse"): "opens a file picker on your screen",
            ("GET", "/api/library/browse_folder"): "opens a folder picker on your screen",
        }
        if not ARGS.download:
            for path in ("/api/rtsp/download", "/api/visual_search/setup", "/api/deep_search/setup"):
                on_purpose[("POST", path)] = "downloads files; run with --download"
        for key, reason in on_purpose.items():
            say("left out on purpose:", *key, "-", reason)
        unexpected = [x for x in missed if x not in on_purpose]
        expect(not unexpected, f"{len(unexpected)} routes were not reached")


# ══════════════════════════════════════════════════════════════════════════
# 10. Launch the app the way you do, with a password
# ══════════════════════════════════════════════════════════════════════════
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@section("launch", "Start run_gui.py as its own program, with login")
def s_launch():
    port = free_port()
    env = child_env()
    env["SVCS_DASHBOARD_PASSWORD"] = "test-password-123"
    wrapper = (
        "import sys, runpy, platformdirs\n"
        "class D:\n"
        "    def __init__(s,*a,**k):\n"
        f"        s.user_data_dir={str(BOX / 'launch_data')!r}\n"
        f"        s.user_config_dir={str(BOX / 'launch_config')!r}\n"
        f"        s.user_cache_dir={str(BOX / 'launch_cache')!r}\n"
        "platformdirs.PlatformDirs=D\n"
        f"sys.argv=['run_gui.py','--port','{port}','--no-browser','--no-sync','--username','tester']\n"
        f"runpy.run_path({str(REPO / 'run_gui.py')!r}, run_name='__main__')\n")
    log_path = OUT / "run_gui.log"
    log = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-c", wrapper], cwd=REPO, env=env, stdout=log, stderr=log)
    base = f"http://127.0.0.1:{port}"
    auth = {"Authorization": "Basic " + base64.b64encode(b"tester:test-password-123").decode()}
    try:
        with check("run_gui.py starts and serves the dashboard"):
            def up():
                if proc.poll() is not None:
                    raise AssertionError(f"run_gui.py exited, see {log_path}")
                with contextlib.suppress(OSError):
                    return Client(base, auth).get("/api/status", quiet=True)
            wait_for(up, 120, "run_gui.py to listen")
            Client(base, auth).get("/api/capabilities")
        with check("no password or wrong password is refused"):
            Client(base).get("/api/status", expect_status=401)
            wrong = {"Authorization": "Basic " + base64.b64encode(b"tester:nope").decode()}
            Client(base, wrong).get("/api/status", expect_status=401)
        with check("a web page from another site cannot send commands"):
            Client(base, auth).post("/api/stop", headers={"Origin": "http://evil.example"},
                                    expect_status=403)
        with check("a spoofed host name is refused (DNS rebinding)"):
            Client(base, auth).get("/api/status", headers={"Host": "evil.example"},
                                   expect_status=(400, 403, 421))
        with check("a paired phone can use its token but cannot manage devices"):
            minted = Client(base, auth).post("/api/auth/tokens", {"label": "phone"}).json()
            phone = Client(base, {"Authorization": "Bearer " + minted["token"]})
            phone.get("/api/status")
            phone.request("PUT", "/api/push/endpoint", body={"endpoint": "http://127.0.0.1:9/up"})
            phone.get("/api/push/endpoint")
            phone.request("DELETE", "/api/push/endpoint")
            phone.get("/api/auth/tokens", expect_status=403)
            Client(base, auth).request("DELETE", f"/api/auth/tokens/{minted['id']}")
            phone.get("/api/status", expect_status=401)
        with check("browser safety headers are present"):
            r = Client(base, auth).get("/", quiet=True)
            for name in ("X-Frame-Options", "X-Content-Type-Options", "Content-Security-Policy"):
                say(name, "=", r.headers.get(name))
            expect(r.headers.get("X-Frame-Options") or "frame-ancestors" in
                   (r.headers.get("Content-Security-Policy") or ""), "page can be framed")
        if ARGS.ui:
            ui_walk(base)
        else:
            with check("click through the dashboard in a browser"):
                raise Skip("run with --ui")
    finally:
        proc.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(10)
        log.close()
        say("server log:", log_path)


def ui_walk(base: str):
    with check("open every tab in a real browser, screenshot each, collect script errors"):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise Skip("playwright not installed: uv run --with playwright python scripts/dev/feature_test.py --ui")
        shots = OUT / "screenshots"
        shots.mkdir(exist_ok=True)
        with sync_playwright() as p:
            browser = None
            for opts in ({"channel": "msedge"}, {"channel": "chrome"}, {}):
                try:
                    # The browser needs your real environment to start. The page it
                    # opens is still the sandboxed server.
                    browser = p.chromium.launch(env=dict(ORIGINAL_ENV), **opts)
                    break
                except Exception as exc:  # noqa: BLE001
                    say("could not start", opts.get("channel", "chromium"), "-", str(exc).splitlines()[0])
            if browser is None:
                raise Skip("no Edge, Chrome or Playwright Chromium found")
            page = browser.new_page(http_credentials={"username": "tester",
                                                      "password": "test-password-123"},
                                    viewport={"width": 1400, "height": 900})
            errors: list = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base, wait_until="domcontentloaded")
            time.sleep(3)
            page.screenshot(path=str(shots / "00_first_run.png"))
            for button in ("Skip (use local folder)", "No thanks"):
                try:
                    page.get_by_role("button", name=button).click(timeout=5000)
                    say("answered the first run dialog:", button)
                    time.sleep(1)
                except Exception:  # noqa: BLE001 - not shown
                    say("first run dialog button not shown:", button)
            page.screenshot(path=str(shots / "00_home.png"))
            tabs = page.locator("[role=tab]:visible, [data-tab]:visible, .tab-btn:visible")
            total = tabs.count()
            say(total, "tab buttons found")
            opened = 0
            for i in range(total):
                try:
                    tab = tabs.nth(i)
                    label = (tab.inner_text() or f"tab{i}").strip().split("\n")[0][:30]
                    tab.click(timeout=3000)
                    time.sleep(1)
                    safe = "".join(ch if ch.isalnum() else "_" for ch in label)
                    page.screenshot(path=str(shots / f"{i + 1:02d}_{safe}.png"))
                    opened += 1
                    say("opened", label)
                except Exception as exc:  # noqa: BLE001
                    say("could not click tab", i, str(exc).splitlines()[0])
            browser.close()
        say("screenshots:", shots)
        for e in errors:
            say("page error:", e)
        expect(opened > 0 and not errors, f"opened {opened} tabs, {len(errors)} script errors")


# ══════════════════════════════════════════════════════════════════════════
# 11. The other test suites
# ══════════════════════════════════════════════════════════════════════════
@section("suites", "Existing test suites (Python, JavaScript, Android)")
def s_suites():
    with check("existing pytest suite"):
        if not ARGS.pytest:
            raise Skip("run with --pytest (takes several minutes)")
        # Some tests write to the user profile, so they get the sandbox one too.
        env = dict(ORIGINAL_ENV)
        env.update({k: v for k, v in sandbox_env().items() if not k.startswith(("SVCS_", "PYTHON"))})
        r = run([sys.executable, "-m", "pytest", "-q"], timeout=3600, env=env)
        tail(r.stdout, 30)
        (OUT / "pytest.log").write_text(r.stdout + r.stderr, encoding="utf-8")
        expect(r.returncode == 0, "pytest reported failures, see pytest.log")
    with check("JavaScript unit tests"):
        node = shutil.which("node")
        files = sorted((REPO / "tests" / "js").glob("*.test.*js"))
        if not node or not files:
            raise Skip("Node.js is not installed" if not node else "no *.test.js files in tests/js")
        r = run([node, "--test", *files])
        tail(r.stdout + r.stderr, 15)
        expect(r.returncode == 0, "JavaScript tests failed")
    with check("Android unit tests"):
        if not ARGS.android:
            raise Skip("run with --android")
        android = REPO / "mobile" / "android"
        gradle = android / ("gradlew.bat" if os.name == "nt" else "gradlew")
        r = run([gradle, "testDebugUnitTest"], timeout=3600, env=dict(ORIGINAL_ENV), cwd=android)
        tail(r.stdout + r.stderr, 20)
        expect(r.returncode == 0, "Android tests failed")


# ══════════════════════════════════════════════════════════════════════════
# Run and report
# ══════════════════════════════════════════════════════════════════════════
def main() -> int:
    if ARGS.list:
        for name, title, _fn in SECTIONS:
            print(f"  {name:16s} {title}")
        return 0
    wanted = [s.strip() for s in ARGS.only.split(",")] if ARGS.only else None
    unknown = set(wanted or []) - {s[0] for s in SECTIONS}
    if unknown:
        print("Unknown section(s):", ", ".join(sorted(unknown)), "(see --list)")
        return 2

    log_file = open(OUT / "full_log.txt", "w", encoding="utf-8")
    sys.stdout = Tee(sys.__stdout__, log_file)
    sys.stderr = Tee(sys.__stderr__, log_file)
    print(f"SVCS feature test  {datetime.now():%Y-%m-%d %H:%M}")
    print(f"code:    {REPO}")
    print(f"results: {OUT}")
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        git = subprocess.run(["git", "log", "-1", "--format=%h %s"], cwd=REPO,
                             capture_output=True, text=True)
        print("commit: ", git.stdout.strip())
    if ARGS.sabotage:
        print(f"\n*** {ARGS.sabotage} is deliberately broken. You SHOULD see FAIL below. ***")

    started = time.time()
    try:
        for name, title, fn in SECTIONS:
            if wanted and name not in wanted:
                continue
            if name == "routes_left" and wanted is None and "surveillance.server.app" not in sys.modules:
                continue
            CURRENT[0] = name
            print(f"\n{'═' * 70}\n{title.upper()}  [{name}]\n{'═' * 70}")
            try:
                fn()
            except Skip as s:
                with check(f"section {name}"):
                    raise Skip(str(s))
            except Exception as exc:  # noqa: BLE001
                with check(f"section {name} crashed"):
                    raise exc
    except KeyboardInterrupt:
        print("\nStopped by you. Partial results follow.")

    CURRENT[0] = "safety"
    with check("your real SVCS folders are unchanged"):
        after = snapshot(REAL_DIRS)
        changed = sorted(set(REAL_BEFORE.items()) ^ set(after.items()))
        for d in REAL_DIRS:
            say("watched:", d, "(exists)" if d.is_dir() else "(not there)")
        say(f"{len(REAL_BEFORE)} files before, {len(after)} after")
        for path, _ in changed[:10]:
            say("changed:", path)
        expect(not changed, "files changed (is the installed SVCS running and recording?)")

    if "srv" in _SERVER:
        with contextlib.suppress(Exception):
            _SERVER["srv"].shutdown()

    if COVERAGE:
        COVERAGE.stop()
        COVERAGE.save()
        with contextlib.suppress(Exception):
            with open(OUT / "coverage_by_file.txt", "w", encoding="utf-8") as fh:
                percent = COVERAGE.report(file=fh, show_missing=True, ignore_errors=True)
            COVERAGE.html_report(directory=str(OUT / "coverage_html"), ignore_errors=True)
            print(f"\nLines of SVCS that ran inside this process: {percent:.0f}%")
            print(f"  open {OUT / 'coverage_html' / 'index.html'} to see every line, run or not")

    count = {k: sum(r["status"] == k for r in RESULTS) for k in ("PASS", "FAIL", "SKIP")}
    print(f"\n{'═' * 70}")
    print(f"PASS {count['PASS']}   FAIL {count['FAIL']}   SKIP {count['SKIP']}   "
          f"in {(time.time() - started) / 60:.1f} minutes")
    for status in ("FAIL", "SKIP"):
        rows = [r for r in RESULTS if r["status"] == status]
        if rows:
            print(f"\n{status}:")
            for r in rows:
                print(f"  [{r['n']:03d}] {r['section']}: {r['title']}\n          {r['why']}")
    (OUT / "results.json").write_text(json.dumps(RESULTS, indent=2), encoding="utf-8")
    print(f"\nLog and output files: {OUT}")
    sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__
    log_file.flush()
    return 1 if count["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
