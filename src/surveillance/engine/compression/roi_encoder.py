"""
roi_encoder.py

ROI-aware video encoding using FFmpeg.
Foreground regions (people, vehicles) are encoded at high quality.
Background is encoded at aggressive compression or as periodic keyframes only.

Requires: ffmpeg installed and on PATH, ffmpeg-python package.
All encoding uses libx264 (open source, royalty-free, runs on CPU).
"""

import cv2
import ffmpeg
import logging
import numpy as np
import subprocess
from pathlib import Path
from datetime import datetime

# Encryption is imported lazily in finish_segment so the encoder still works
# on machines where the `cryptography` package is not installed.
try:
    from surveillance.crypto.encryption import encrypt_file as _encrypt_file
    from surveillance.crypto.encryption import is_available as _crypto_installed
    _CRYPTO_AVAILABLE = _crypto_installed()
except ImportError:
    _CRYPTO_AVAILABLE = False

# In-flight output guard (R4 Phase 3 review): register the segment path being
# written so retention never deletes a clip mid-encode.
from surveillance.storage import active_outputs as _active_outputs

log = logging.getLogger(__name__)


def _unique_segment_path(output_dir, camera_id: str, timestamp: str,
                         mode: str | None = None) -> Path:
    """Output path for a segment, never one that already exists.

    The name is ``<camera>_<mode>_<timestamp>.mp4``, e.g.
    ``gate_mode2_20261227T140009Z.mp4``, so clips of one source made in
    different modes can be told apart in any file list. Callers that have no
    mode (demo and legacy paths) get ``<camera>_<timestamp>.mp4``.

    The timestamp has one second resolution, and a file processed faster than
    real time can finish several segments inside one second. Without this the
    later ones silently replaced the earlier ones (ffmpeg runs with
    overwrite_output) while the index still listed every segment. The first
    segment of a second keeps the plain name; later ones get _1, _2, ...
    The timestamp stored in the database is unchanged.
    """
    stem = f"{camera_id}_{mode}_{timestamp}" if mode else f"{camera_id}_{timestamp}"
    base = Path(output_dir) / f"{stem}.mp4"
    candidate, n = base, 0
    while candidate.exists():
        n += 1
        candidate = base.with_name(f"{stem}_{n}.mp4")
    return candidate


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

from surveillance.engine.motion.background_subtraction import ForegroundRegion
from surveillance.storage.db import initialize_database, insert_segment, get_connection
from surveillance.storage import box_track
from surveillance.engine import gpu_use
from surveillance.media.ffmpeg import ffmpeg_path, ffprobe_path, LOCAL_INPUT_PROTOCOLS   # bundled-first ffmpeg resolution (TASK 2.3)


def draw_corner_overlay(frame: np.ndarray, mode_label: str, elapsed_s: int,
                        time_text: str | None = None) -> None:
    """Burn a semi-transparent info box into the top-left corner of *frame*.

    Modifies the array in-place. Shows the mode name on the first line and
    a MM:SS elapsed timer on the second. Designed to match the HLS live-stream
    overlay so saved segments and the live preview look identical.

    Args:
        frame:      BGR uint8 numpy array (modified in-place).
        mode_label: Short mode string, e.g. "MODE 0 · 24/7".
        elapsed_s:  Seconds elapsed since the segment started.
    """
    if time_text:
        lines = [mode_label, time_text]
    else:
        mins, secs = divmod(elapsed_s, 60)
        lines = [mode_label, f"{mins:02d}:{secs:02d}"]

    # Scale with the picture so the label stays readable on 1080p and 4K.
    k          = max(1.0, frame.shape[0] / 540.0)
    font       = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = 0.42 * k
    thickness  = max(1, int(round(k)))
    line_h     = int(18 * k)
    padding    = int(6 * k)

    sizes = [cv2.getTextSize(ln, font, font_scale, thickness)[0] for ln in lines]
    box_w = max(sz[0] for sz in sizes) + 2 * padding
    box_h = len(lines) * line_h + 2 * padding

    bx1, by1 = 8, 8
    bx2, by2 = bx1 + box_w, by1 + box_h

    # Darken only the box (corners inclusive, like a filled cv2.rectangle).
    # Blending a black copy of the whole frame gives the same pixels, since
    # 0.55*p + 0.45*p == p outside the box, but costs a full-frame copy and
    # blend on every frame.
    box = frame[by1:by2 + 1, bx1:bx2 + 1]
    if box.size:
        frame[by1:by2 + 1, bx1:bx2 + 1] = cv2.addWeighted(
            np.zeros_like(box), 0.55, box, 0.45, 0)

    y = by1 + padding + line_h - 4
    for ln in lines:
        cv2.putText(frame, ln, (bx1 + padding, y),
                    font, font_scale, (255, 255, 255), thickness, cv2.LINE_AA)
        y += line_h


_MODE_LABELS = {
    "mode0": "MODE 0 - 24/7",
    "mode1": "MODE 1 - EVENT",
    "mode2": "MODE 2 - SMART",
    "mode3": "MODE 3 - OBJ ONLY",
}

#: Box colors (BGR) by what YOLO said is inside; anything else stays green.
_VEHICLES = {"car", "truck", "bus", "motorcycle", "bicycle"}


def _box_color(label: str) -> tuple[int, int, int]:
    name = (label or "").split(" ")[0].lower()
    if name == "person":
        return (0, 165, 255)      # orange
    if name in _VEHICLES:
        return (255, 160, 0)      # blue
    return (0, 255, 0)            # green: moving, not classified


def draw_labeled_boxes(out: np.ndarray, boxes, labels=None) -> None:
    """Draw each ROI box, with its class name (e.g. "person") when known."""
    h, w = out.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    k = max(1.0, h / 540.0)
    fs, th_line = 0.45 * k, max(2, int(round(2 * k)))
    for i, (bx, by, bw, bh) in enumerate(boxes):
        x1, y1 = max(0, bx), max(0, by)
        x2, y2 = min(w, bx + bw), min(h, by + bh)
        if x2 <= x1 or y2 <= y1:
            continue
        label = (labels[i] if labels and i < len(labels) else "") or ""
        color = _box_color(label)
        cv2.rectangle(out, (x1, y1), (x2, y2), color, th_line)
        if label:
            tt = max(1, int(round(k)))
            (tw, th), _ = cv2.getTextSize(label, font, fs, tt)
            ty = y1 - 4 if y1 - th - 6 >= 0 else y1 + th + 4
            cv2.rectangle(out, (x1, ty - th - 3), (x1 + tw + 6, ty + 3), color, -1)
            cv2.putText(out, label, (x1 + 3, ty), font, fs, (0, 0, 0), tt, cv2.LINE_AA)


# Cached encoder availability - `_ffmpeg_has_encoder()` checks the ffmpeg
# binary on PATH for a given encoder name and caches the result. Used by
# ROIEncoder to fall back from libsvtav1 → libx264 when the running ffmpeg
# build doesn't ship libsvtav1 (Ubuntu 22.04 stock, basic Windows ffmpeg).
# Author: Bloodawn (KheivenD), 2026-05-03 (codec-default flip).
_ENCODER_CACHE: dict = {}

# Codecs ROIEncoder knows how to drive (R4 Phase 2 adds x265 + hardware
# NVENC encoders; anything else falls back to libx264).
_KNOWN_CODECS = {
    "libx264", "libx265", "libsvtav1", "libaom-av1", "av1",
    "h264_nvenc", "hevc_nvenc", "av1_nvenc",
}

# NVENC speed presets are p1 (fastest) .. p7 (best); map the x264-style
# preset names the rest of the app uses onto that scale.
_NVENC_PRESETS = {
    "ultrafast": "p1", "superfast": "p2", "veryfast": "p3",
    "faster": "p4", "fast": "p4", "medium": "p5",
    "slow": "p6", "slower": "p7", "veryslow": "p7",
}

# Stands for "no cap" on NVENC, which needs an explicit rate to mean it.
_NVENC_NO_CAP_KBPS = 300_000

# Activity-grid geometry for encoder-level ROI (R4 Phase 2 finding 1).
# 16x9 cells on a 16:9 frame = square-ish cells; coarse on purpose - the goal
# is "which parts of this static scene ever see motion", not per-object masks.
_ROI_GRID_W = 16
_ROI_GRID_H = 9
# A cell counts as "static" (eligible for addroi degradation) once its decayed
# activity falls BELOW this. A cell that saw one box (1.0) then goes quiet
# decays 1.0 -> 0.5 -> 0.25 and crosses under 0.5 after ~2 idle segments, so
# the *= 0.5 aging actually reclassifies stale motion within a few segments
# (a pure "<= 0.0" test never fires: 0.5**n only underflows to 0 after ~1075
# halvings, making the decay dead). Fail-safe: a currently/recently active
# cell (>= threshold) is always protected at full quality.
_ROI_ACTIVE_THRESH = 0.5

# Static-scene measurement (R5 TASK 5.2)
# Is the camera ACTUALLY static? The R4 ROI cannot tell: if the camera shakes or
# hunts exposure, "background" cells are not really background. This measures
# staticity from the foreground signal the pipeline already produces, so no
# second detector is introduced.
#
# The score is the time-averaged fraction of grid cells covered by foreground.
# A fixed camera with intermittent motion parks near zero (a walker lights a
# handful of 144 cells); shake or exposure hunting lights most of the frame.
# Above this fraction the static assumption is not trusted.
#
# NOTE ON SCOPE: 5.2 originally also proposed pushing background QP harder once
# static. That was built and then REMOVED, because measurement refuted it: file
# size is flat above qoffset ~0.30 while VMAF falls steeply (on noisy static
# footage, qoffset 0.30 -> 759,847 B @ VMAF 95.65 vs 0.80 -> 780,159 B @ 67.23,
# i.e. bigger AND 28 VMAF points worse). R4's default ROI already sits at 0.43,
# past the knee, so there are no bits left to reclaim by quantizing background
# harder. What genuinely shrinks static-camera footage is keyframe frequency,
# which is TASK 5.3's scope; this score is the signal 5.3 gates on. Full
# measurements and reasoning: docs/BLOCKERS.md.
_STATIC_SCENE_MAX_ACTIVE_FRAC = 0.35
# Frames of observation before the score is trusted at all: a cold start must
# not let one empty frame declare the scene static.
_STATIC_SCENE_MIN_FRAMES = 30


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
_AV1_CODECS = ("libaom-av1", "libsvtav1", "av1", "av1_nvenc")

# The quality number a user gives, on the H.264 scale. 0 is left out on
# purpose: NVENC reads cq 0 as "automatic", the opposite of what was asked.
# Above 51 x264 silently stops at 51 and NVENC refuses to start.
CRF_USER_MIN, CRF_USER_MAX = 1, 51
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


def _clip_box(box, w: int, h: int) -> tuple[int, int, int, int] | None:
    """(x1, y1, x2, y2) of an (x, y, w, h) box clipped to the frame, or None if empty."""
    bx, by, bw, bh = (int(v) for v in box)
    x1, y1 = max(0, bx), max(0, by)
    x2, y2 = min(w, bx + bw), min(h, by + bh)
    if x2 > x1 and y2 > y1:
        return x1, y1, x2, y2
    return None


def _validated_segment_inputs(frames, bboxes_per_frame, background_frame):
    """Check the buffered-segment inputs; return bboxes_per_frame, defaulting to none."""
    if not frames:
        raise ValueError("frames must not be empty")
    shape = frames[0].shape
    if any(f.shape != shape for f in frames):
        raise ValueError("All frames must have the same shape")
    if background_frame is not None and background_frame.shape != shape:
        raise ValueError("background_frame must have the same shape as frames")
    if bboxes_per_frame is None:
        bboxes_per_frame = [[] for _ in frames]
    if len(bboxes_per_frame) != len(frames):
        raise ValueError(
            f"bboxes_per_frame length {len(bboxes_per_frame)} "
            f"must match frames length {len(frames)}"
        )
    return bboxes_per_frame


def _require_encoded_output(output_path, return_code: int, timestamp: str) -> None:
    """Raise unless FFmpeg exited cleanly and left a non-empty file."""
    if return_code != 0:
        raise RuntimeError(
            f"FFmpeg failed while encoding segment {timestamp} "
            f"(exit code {return_code})."
        )
    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(
            f"FFmpeg produced no output for segment {timestamp}. "
            "Check that ffmpeg is installed and on PATH."
        )


def _listed_boxes(boxes, labels, unlisted):
    """The boxes, and their labels, that are drawn and recorded."""
    listed = [i for i in range(len(boxes)) if i not in (unlisted or ())]
    return ([boxes[i] for i in listed],
            None if labels is None else [labels[i] for i in listed])


class ROIEncoder:
    """
    Encodes video with separate quality tiers for foreground and background.

    Strategy:
      - Background: encoded at high CRF (low quality, small size).
      - Foreground ROIs: encoded at low CRF (high quality, preserves detail).

    encode_segment() accepts raw numpy frames and pipes them directly to FFmpeg
    via stdin, avoiding any lossy intermediate file format.

    encode_frame_sequence() is kept for backward compatibility with code that
    passes a pre-written video file path.
    """

    #: "mode0".."mode3", set by the pipeline so it appears in output names.
    mode: str | None = None

    def __init__(
        self,
        output_dir: str = "outputs/",
        foreground_crf: int = 18,
        background_crf: int = 40,
        preset: str = "ultrafast",
        db_path: str = "outputs/metadata.db",
        draw_roi_boxes: bool = False,
        codec: str = "libsvtav1",
        max_bitrate_kbps: int = 0,
        denoise: str = "",
        roi_qp: bool = False,
        gop_seconds: int = 20,
    ):
        """
        Args:
            output_dir: Where to write compressed output files.
            foreground_crf: CRF for foreground ROIs. 18 is visually lossless
                            on libx264; the equivalent for AV1 codecs is
                            roughly 23 (auto-translated when codec is AV1).
            background_crf: CRF for background. 40 on libx264 gives heavy
                            compression; for AV1 we map to ~50 internally.
            preset: FFmpeg speed preset. ``ultrafast`` is the libx264 default;
                    for AV1 codecs we translate to ``cpu-used 8`` (libaom-av1)
                    or ``preset 10`` (libsvtav1).
            db_path: SQLite database path for the metadata index.
            draw_roi_boxes: When True, burn green ROI boxes into encoded output.
                            Keep False for archival/integrity-preserving output.
            codec: One of "libx264" (default, royalty-free patents mostly
                   expired), "libaom-av1" (Alliance for Open Media reference
                   AV1, royalty-free), or "libsvtav1" (Intel SVT-AV1, faster
                   AV1 encoder when available). Author: Bloodawn (KheivenD),
                   2026-05-02 - adds ROADMAP 4.2 codec selector.
                   R4 Phase 2 (docs/RESEARCH-COMPRESSION.md) adds "libx265"
                   and the hardware encoders "h264_nvenc" / "hevc_nvenc" /
                   "av1_nvenc" (right default for real-time ingest when a GPU
                   is present); all fall back to libx264 when missing.
            max_bitrate_kbps: Optional storage cap (capped CRF). 0 = uncapped.
                   x264/x265/NVENC get -maxrate/-bufsize (2s buffer); SVT-AV1
                   gets mbr= (soft cap, CRF-only). R4 Phase 2 finding 3.
            denoise: Optional pre-encode denoiser: "" (off), "hqdn3d" (cheap
                   spatial+temporal) or "atadenoise" (temporal, static-camera
                   friendly). Cuts night/IR bitrate at CPU cost; can soften
                   plate/face detail, so opt-in. R4 Phase 2 finding 5.
            roi_qp: Opt-in encoder-level ROI (x264/x265 only): long-static
                   grid cells are degraded via addroi QP offsets instead of
                   pixel surgery. Boxes refresh per segment (the CLI filter
                   is fixed per process). R4 Phase 2 finding 1.
            gop_seconds: Keyframe interval in seconds (long GOP for static
                   cameras; x264's default is only 250 frames). 0 keeps the
                   FFmpeg default. R4 Phase 2 finding 2.
        """
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        # Codec resolution with safe fallback. Default is libsvtav1 (set as
        # of 2026-05-03 - gives ~25 % smaller output than libx264). If the
        # running ffmpeg doesn't ship libsvtav1 we silently fall back to
        # libx264 so a fresh clone on a stock Ubuntu / basic Windows ffmpeg
        # install keeps working without the user knowing what to do.
        # Author: Bloodawn (KheivenD).
        wanted = (codec or "libsvtav1").strip().lower()
        # What was asked for and the mode that asked, stored with each clip.
        # The pipeline overwrites both right after construction.
        self.codec_requested = wanted
        self.mode: str | None = None
        if wanted not in _KNOWN_CODECS:
            log.warning("Unknown codec %r; falling back to libx264.", wanted)
            wanted = "libx264"
        if wanted != "libx264" and not _ffmpeg_encoder_usable(
                "libaom-av1" if wanted == "av1" else wanted):
            log.warning(
                "Requested codec %s is not usable here (not in this ffmpeg "
                "build, or no GPU/driver for it); falling back to libx264.",
                wanted,
            )
            wanted = "libx264"
        self.codec = wanted

        # CRF scales differ between H.264 (0-51) and AV1 (0-63). Auto-translate
        # the user-supplied "H.264-style" CRFs into the target codec's range
        # so callers don't have to know the difference. av1_nvenc's CQ scale is
        # also 0-63, so it takes the same translation.
        foreground_crf = max(CRF_USER_MIN, min(CRF_USER_MAX, foreground_crf))
        background_crf = max(CRF_USER_MIN, min(CRF_USER_MAX, background_crf))
        if self.codec in _AV1_CODECS:
            # Heuristic mapping: H.264 CRF n -> AV1 CRF n + 5
            self.foreground_crf = min(63, foreground_crf + 5)
            self.background_crf = min(63, background_crf + 5)
        else:
            self.foreground_crf = foreground_crf
            self.background_crf = background_crf
        self.preset = preset
        self.max_bitrate_kbps = max(0, int(max_bitrate_kbps or 0))
        self.denoise = (denoise or "").strip().lower()
        if self.denoise not in ("", "hqdn3d", "atadenoise"):
            log.warning("Unknown denoise filter %r; disabling denoise.", denoise)
            self.denoise = ""
        self.roi_qp = bool(roi_qp)
        self.gop_seconds = max(0, int(gop_seconds or 0))

        # Activity grid for encoder-level ROI (R4 Phase 2 finding 1): counts
        # how often each grid cell saw a foreground box. Long-static cells are
        # degraded via addroi on the NEXT segment's process; the first segment
        # of a session gets no ROI (fail-safe: full quality everywhere).
        self._activity_grid = np.zeros((_ROI_GRID_H, _ROI_GRID_W), dtype=np.float64)
        self._roi_segments_seen = 0

        # Static-scene measurement (R5 TASK 5.2)
        # Running measure of how static the scene really is: the time-averaged
        # fraction of grid cells lit by foreground. Starts pessimistic (1.0 =
        # "assume moving") so a cold start never reports a static scene.
        self._bg_motion_score = 1.0
        self._bg_frames_seen = 0
        self.db_path = db_path
        self.draw_roi_boxes = draw_roi_boxes
        # db.py owns the schema. Delegate initialization so encoder and
        # pipeline always agree on column names and indexes.
        initialize_database(db_path)

        # Streaming API state. None when no segment is open
        self._stream_process: object | None = None
        self._stream_path: Path | None = None
        self._stream_timestamp: str | None = None
        self._stream_camera_id: str = "cam_unknown"
        self._stream_fps: float = 30.0
        self._stream_object_type: str = "unknown"
        self._stream_frame_count: int = 0
        self._stream_roi_count: int = 0
        self._stream_has_targets: bool = False
        self._stream_sharpness_scores: list = []

        # Encryption state (set by begin_segment, applied in finish_segment)
        self._stream_encrypt: bool = False
        self._stream_encrypt_password: str | None = None
        self._stream_encrypt_key_file: str | None = None
        # Segments where encrypt=True was requested but the output stayed
        # plaintext. surveillance.server.services.pipeline_runner reads this so /api/status
        # reports what happened, not what config.encrypt asked for.
        self.encryption_failures: int = 0

        # Cache the audio-presence check so we don't probe every segment.
        # Surveillance cameras virtually never have audio; probing is wasted I/O.
        # Set to None = not yet determined; probe lazily on first encode call.
        self._source_has_audio: bool | None = None

        # Streaming API audio state
        self._stream_source_path: str | None = None

    @staticmethod
    def _copy_bboxes_to_black_frame(
        frame: np.ndarray,
        boxes: list[tuple[int, int, int, int]],
    ) -> np.ndarray:
        """
        Return a full-size black frame with only bbox rectangles copied through.

        This keeps output playable as a normal MP4 while making pixels outside
        the detected object boxes trivially compressible.
        """
        object_only = np.zeros_like(frame)
        h, w = frame.shape[:2]
        for box in boxes:
            clipped = _clip_box(box, w, h)
            if clipped:
                x1, y1, x2, y2 = clipped
                object_only[y1:y2, x1:x2] = frame[y1:y2, x1:x2]
        return object_only

    @staticmethod
    def _copy_bboxes_to_background_frame(
        background_frame: np.ndarray,
        frame: np.ndarray,
        boxes: list[tuple[int, int, int, int]],
    ) -> np.ndarray:
        """
        Return a frame made from one background keyframe plus current bbox patches.

        This is the mode2 representation: keep static scene context from a clean
        background frame while updating only the detected moving-object boxes.
        """
        composed = background_frame.copy()
        h, w = frame.shape[:2]
        for box in boxes:
            clipped = _clip_box(box, w, h)
            if clipped:
                x1, y1, x2, y2 = clipped
                composed[y1:y2, x1:x2] = frame[y1:y2, x1:x2]
        return composed

    @staticmethod
    def _compress_background_outside_bboxes(
        frame: np.ndarray,
        boxes: list[tuple[int, int, int, int]],
        *,
        downscale: int = 8,
    ) -> np.ndarray:
        """
        Visually degrade pixels outside ROI boxes while preserving ROI pixels.

        H.264 cannot use two CRFs inside a single frame in this pipeline. This
        preprocessing creates the practical equivalent for normal MP4 output:
        background pixels are made low-detail/easy to compress, then foreground
        boxes are copied back at full detail before encoding.
        """
        if downscale <= 1:
            return frame

        h, w = frame.shape[:2]
        small_w = max(1, w // downscale)
        small_h = max(1, h // downscale)
        low_detail = cv2.resize(frame, (small_w, small_h), interpolation=cv2.INTER_AREA)
        out = cv2.resize(low_detail, (w, h), interpolation=cv2.INTER_LINEAR)
        for box in boxes:
            clipped = _clip_box(box, w, h)
            if clipped:
                x1, y1, x2, y2 = clipped
                out[y1:y2, x1:x2] = frame[y1:y2, x1:x2]
        return out

    def _render_frame(
        self,
        frame: np.ndarray,
        boxes,
        *,
        object_only: bool,
        background_frame: np.ndarray | None,
        compress_background: bool,
        draw_boxes: bool,
        mode_label: str,
        elapsed_s: int,
        labels: list[str] | None = None,
        time_text: str | None = None,
        drawn=None,
    ) -> np.ndarray:
        """Apply mode compositing, green ROI boxes and the corner overlay.

        Never modifies ``frame``: the compositing helpers return new arrays and
        the pass-through case is copied before anything is drawn on it.
        """
        if object_only:
            out = self._copy_bboxes_to_black_frame(frame, boxes)
        elif background_frame is not None:
            out = self._copy_bboxes_to_background_frame(background_frame, frame, boxes)
        elif compress_background:
            out = self._compress_background_outside_bboxes(frame, boxes)
        else:
            out = frame

        if drawn is not None:
            boxes, labels = drawn
        draw_boxes = draw_boxes and bool(boxes)
        if (draw_boxes or mode_label) and out is frame:
            out = frame.copy()

        if draw_boxes:
            draw_labeled_boxes(out, boxes, labels)

        if mode_label:
            draw_corner_overlay(out, mode_label, elapsed_s, time_text)
        return out

    def _file_tag(self, codec: str, crf: int) -> str:
        """Comment written inside the video, so the file itself says how it was made."""
        mode = f" mode={self.mode}" if self.mode else ""
        return f"comment=SVCS codec={codec} crf={crf}{mode}"

    # Output-argument builders (R4 Phase 2, docs/RESEARCH-COMPRESSION.md).
    # Pure functions of encoder state so tests can assert the exact FFmpeg
    # arguments without running an encode.

    def build_kwargs_at(self, fps: float) -> dict:
        """Foreground-quality output kwargs at ``fps`` (test/inspection helper)."""
        return self._build_output_kwargs(self.foreground_crf, fps)

    def _build_output_kwargs(self, crf: int, fps: float,
                             codec: str | None = None) -> dict:
        """FFmpeg output kwargs for one segment: codec, quality, long GOP,
        optional capped-CRF rate bound."""
        codec = (codec or self.codec or "libx264").lower()
        safe_fps = fps if fps and fps > 0 else 30.0
        gop = int(round(self.gop_seconds * safe_fps)) if self.gop_seconds else 0
        kbps = self.max_bitrate_kbps
        kw: dict = {"vcodec": codec, "pix_fmt": "yuv420p"}
        if codec in ("libaom-av1", "av1"):
            kw.update(self._av1_aom_kwargs(crf, gop))
        elif codec == "libsvtav1":
            kw.update(self._svtav1_kwargs(crf, gop, kbps))
        elif codec in ("h264_nvenc", "hevc_nvenc", "av1_nvenc"):
            kw.update(self._nvenc_kwargs(crf, gop, kbps))
            gpu_use.note(gpu_use.ENCODING)
        else:  # libx264 / libx265
            kw.update(self._x26x_kwargs(crf, gop, kbps))
        return kw

    @staticmethod
    def _av1_aom_kwargs(crf: int, gop: int) -> dict:
        kw: dict = {"crf": crf, "cpu-used": 8, "row-mt": 1}   # fastest, threaded rows
        if gop:
            kw["g"] = gop
        return kw

    @staticmethod
    def _svtav1_kwargs(crf: int, gop: int, kbps) -> dict:
        kw: dict = {"crf": crf, "preset": 10}
        params = []
        if gop:
            params.append(f"keyint={gop}")
        if kbps:
            # SVT-AV1's capped CRF: soft max bitrate in kbps (CRF-only).
            params.append(f"mbr={kbps}")
        if params:
            kw["svtav1-params"] = ":".join(params)
        return kw

    def _nvenc_kwargs(self, crf: int, gop: int, kbps) -> dict:
        # Constant-quality VBR: the NVENC analogue of CRF. b:v 0 lets CQ
        # drive the rate; av1_nvenc's CQ scale (0-63) got the same +5
        # translation as the software AV1 encoders in __init__.
        kw: dict = {"rc": "vbr", "cq": crf, "b:v": "0",
                    "preset": _NVENC_PRESETS.get(self.preset, "p4")}
        if gop:
            kw["g"] = gop
        # With no cap NVENC still applies a low ceiling of its own, so every
        # quality number below about 20 gave the same file. Lift it.
        ceiling = kbps or _NVENC_NO_CAP_KBPS
        kw["maxrate"] = f"{ceiling}k"
        kw["bufsize"] = f"{2 * ceiling}k"
        return kw

    def _x26x_kwargs(self, crf: int, gop: int, kbps) -> dict:
        kw: dict = {"crf": crf, "preset": self.preset}
        if gop:
            kw["g"] = gop
        if kbps:
            # Classic capped CRF: CRF quality target bounded by VBV.
            kw["maxrate"] = f"{kbps}k"
            kw["bufsize"] = f"{2 * kbps}k"
        return kw

    def _build_vf(self, frame_w: int, frame_h: int) -> str | None:
        """The -vf chain for one segment: optional denoise, then ROI rects."""
        parts: list[str] = []
        if self.denoise:
            parts.append(self.denoise)
        parts.extend(self._build_roi_filters(frame_w, frame_h))
        return ",".join(parts) if parts else None

    def _background_qoffset(self) -> float:
        """The addroi qoffset applied to long-static (background) cells.

        A fraction of the codec's full QP range, approximating the configured
        CRF gap and capped well below addroi's +1.0 extreme.

        The 0.6 cap is not arbitrary caution, and R5 TASK 5.2 tried and failed
        to raise it: measured size is FLAT above qoffset ~0.30 while VMAF falls
        steeply, so quantizing background harder than this buys no bytes and
        only costs quality. See docs/BLOCKERS.md for the measurements.
        """
        qoff = (self.background_crf - self.foreground_crf) / 51.0
        return max(0.05, min(0.6, qoff))

    def _build_roi_filters(self, frame_w: int, frame_h: int) -> list[str]:
        """addroi filter instances degrading long-static grid cells.

        Only for libx264/libx265 (verified: libsvtav1/libaom and the FFmpeg
        NVENC wrapper do not consume ROI side data). Cells that saw NO
        foreground activity in the recent segments get a positive qoffset
        scaled from the foreground/background CRF gap; anything with activity
        keeps full quality. Requires >= 2 prior segments of observation so a
        fresh session never degrades unproven areas.
        """
        if not self.roi_qp or self.codec not in ("libx264", "libx265"):
            return []
        if self._roi_segments_seen < 2:
            return []
        grid = self._activity_grid
        if grid is None or float(grid.sum()) <= 0.0:
            # No motion observed anywhere yet: nothing is PROVEN active, so
            # degrade nothing (fail-safe direction).
            return []
        # A cell is degradable only once its decayed activity drops below the
        # threshold; recently-active cells stay full quality (fail-safe).
        static_mask = grid < _ROI_ACTIVE_THRESH
        qoff = self._background_qoffset()
        gh, gw = grid.shape
        cell_w = frame_w / gw
        cell_h = frame_h / gh
        filters: list[str] = []
        for row in range(gh):
            run_start = None
            for col in range(gw + 1):
                is_static = col < gw and bool(static_mask[row, col])
                if is_static and run_start is None:
                    run_start = col
                elif not is_static and run_start is not None:
                    x = int(run_start * cell_w)
                    wpx = int((col - run_start) * cell_w)
                    y = int(row * cell_h)
                    hpx = int(cell_h)
                    filters.append(
                        f"addroi=x={x}:y={y}:w={wpx}:h={hpx}:qoffset={qoff:.3f}")
                    run_start = None
        # Hard cap: an absurd number of tiny rects means the scene is mostly
        # active anyway; drop ROI rather than build a mile-long filter graph.
        return filters if len(filters) <= 40 else []

    def _on_segment_opened(self) -> None:
        """Age the activity grid so stale motion decays over a few segments."""
        self._roi_segments_seen += 1
        if self._activity_grid is not None:
            self._activity_grid *= 0.5

    def _note_roi_activity(self, boxes, frame_w: int, frame_h: int) -> None:
        """Mark grid cells covered by this frame's foreground boxes.

        Also updates the static-scene score (R5 TASK 5.2) from the SAME
        foreground signal, so no second motion detector is introduced.
        """
        if frame_w <= 0 or frame_h <= 0:
            return
        grid = self._activity_grid
        gh, gw = grid.shape
        touched = np.zeros((gh, gw), dtype=bool)
        for bx, by, bw, bh in (boxes or []):
            c0 = max(0, min(gw - 1, int(bx * gw / frame_w)))
            c1 = max(0, min(gw - 1, int((bx + max(1, bw)) * gw / frame_w)))
            r0 = max(0, min(gh - 1, int(by * gh / frame_h)))
            r1 = max(0, min(gh - 1, int((by + max(1, bh)) * gh / frame_h)))
            grid[r0:r1 + 1, c0:c1 + 1] += 1.0
            touched[r0:r1 + 1, c0:c1 + 1] = True
        # Static score: EMA of the per-frame lit-cell fraction. An empty frame
        # (no boxes) legitimately scores 0 and pulls the average toward static.
        frac = float(touched.sum()) / float(gh * gw)
        alpha = 0.05
        self._bg_motion_score = (1.0 - alpha) * self._bg_motion_score + alpha * frac
        self._bg_frames_seen += 1

    @property
    def background_motion_score(self) -> float:
        """Time-averaged fraction of the frame showing foreground (0 = static)."""
        return self._bg_motion_score

    def scene_is_static(self) -> bool:
        """True when the camera is measurably static (R5 TASK 5.2).

        Camera shake or auto-exposure lights most of the grid and fails this
        check, so callers can fall back rather than assume a stable scene.
        TASK 5.3 gates GOP extension on this: holding one reference across a
        long stretch is only safe when the stretch is genuinely static.
        """
        if self._bg_frames_seen < _STATIC_SCENE_MIN_FRAMES:
            return False        # not enough evidence yet; stay conservative
        return self._bg_motion_score <= _STATIC_SCENE_MAX_ACTIVE_FRAC

    def encode_segment(
        self,
        frames: list[np.ndarray],
        bboxes_per_frame: list[list[tuple[int, int, int, int]]] | None = None,
        camera_id: str = "cam_unknown",
        fps: float = 30.0,
        object_type="unknown",
        draw_roi_boxes: bool | None = None,
        object_only: bool = False,
        background_frame: np.ndarray | None = None,
        mode_label: str = "",
        avg_sharpness: float | None = None,
        sharpness_label: str | None = None,
        source_path: str | None = None,
    ) -> dict:
        """
        Encode a list of raw BGR numpy frames into a compressed MP4.

        Frames are piped directly to FFmpeg via stdin. No intermediate file,
        no quality loss from a lossy codec like XVID. The CRF is chosen based
        on whether any bounding boxes are present: foreground_crf when targets
        are detected, background_crf otherwise.

        Args:
            frames: List of BGR uint8 numpy arrays, all the same shape.
            bboxes_per_frame: Optional bounding boxes per frame as (x,y,w,h) tuples.
                              Used to determine foreground/background CRF selection.
                              If None, treated as background-only.
            camera_id: Camera identifier for output filename and DB row.
            fps: Frames per second for the output video.
            object_type: Metadata label stored with this segment.
            draw_roi_boxes: Override for whether ROI boxes are burned into this
                            encoded output. Defaults to the encoder instance setting.
            object_only: When True, encode normal full-size MP4 frames but copy
                         only bbox rectangles onto a black canvas before
                         compression. Used by mode3.
            background_frame: Optional clean BGR background keyframe. When
                              provided, encode each frame by copying only bbox
                              rectangles from that frame onto this background.
                              Used by mode2.

        Returns:
            Dict with keys:
              file_path      - str path to the compressed output MP4
              avg_sharpness  - mean Laplacian variance of target ROIs (float or None)
              sharpness_label - perceptual resolution label e.g. "~720p (sharp)" (or None)

        Raises:
            ValueError: If frames is empty or frames have inconsistent shapes.
            RuntimeError: If FFmpeg fails or the output file is missing/empty.
        """
        bboxes_per_frame = _validated_segment_inputs(frames, bboxes_per_frame, background_frame)
        shape = frames[0].shape

        has_targets = any(len(b) > 0 for b in bboxes_per_frame)
        crf = self.foreground_crf if has_targets else self.background_crf
        roi_count = sum(len(b) for b in bboxes_per_frame)

        timestamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
        output_path = _unique_segment_path(self.output_dir, camera_id, timestamp, self.mode)

        h, w = shape[:2]
        _ffmpeg_args = (
            ffmpeg
            .input("pipe:0", format="rawvideo", pix_fmt="bgr24", s=f"{w}x{h}", framerate=fps)
            .output(
                str(output_path),
                # Legacy buffered path stays on libx264 (demo/back-compat) but
                # picks up the long-GOP + capped-CRF settings (R4 Phase 2).
                **self._build_output_kwargs(crf, fps, codec="libx264"),
                metadata=self._file_tag("libx264", crf),
            )
            .overwrite_output()
            .compile(cmd=ffmpeg_path())
        )
        process = _ffmpeg_pipe_process(_ffmpeg_args)
        # Guard the output from retention while it is written. Cleared in the
        # finally so a failed encode does not stay "active" (undeletable) forever.
        if _active_outputs is not None:
            _active_outputs.mark_active(output_path)
        try:
            return_code = self._pipe_frames(
                process, frames, bboxes_per_frame,
                object_only=object_only,
                background_frame=background_frame,
                draw_boxes=self.draw_roi_boxes if draw_roi_boxes is None else draw_roi_boxes,
                mode_label=mode_label,
                fps=fps,
            )
            _require_encoded_output(output_path, return_code, timestamp)

            # The pipe carries video only; re-attach the source's audio.
            if source_path:
                self._mux_audio_from_source(output_path, source_path)

            insert_segment(
                timestamp=timestamp,
                camera_id=camera_id,
                target_detected=has_targets,
                roi_count=roi_count,
                file_size=output_path.stat().st_size,
                duration=len(frames) / fps,
                file_path=str(output_path),
                object_type=object_type,
                avg_sharpness=avg_sharpness,
                sharpness_label=sharpness_label,
                mode=self.mode,
                codec="libx264",
                codec_requested=self.codec_requested,
                crf=crf,
                db_path=self.db_path,
            )
        finally:
            if _active_outputs is not None:
                _active_outputs.mark_done(output_path)
        return {
            "file_path": str(output_path),
            "avg_sharpness": avg_sharpness,
            "sharpness_label": sharpness_label,
        }

    def _pipe_frames(self, process, frames, bboxes_per_frame, *, object_only,
                     background_frame, draw_boxes, mode_label, fps) -> int:
        """Render and write every buffered frame, then wait for FFmpeg's exit code."""
        safe_fps = fps if fps and fps > 0 else 30.0
        try:
            for frame_idx, (frame, boxes) in enumerate(zip(frames, bboxes_per_frame)):
                out = self._render_frame(
                    frame, boxes,
                    object_only=object_only,
                    background_frame=background_frame,
                    compress_background=False,
                    draw_boxes=draw_boxes,
                    mode_label=mode_label,
                    elapsed_s=int(frame_idx / safe_fps),
                )
                # Writing the array's buffer skips the full-frame copy tobytes() makes.
                process.stdin.write(np.ascontiguousarray(out))
            process.stdin.close()
            try:
                return process.wait(timeout=30.0)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise RuntimeError("FFmpeg timed out encoding segment") from None
        except OSError as exc:  # BrokenPipeError when FFmpeg dies mid-write
            try:
                process.stdin.close()
            except (OSError, ValueError):
                pass
            try:
                process.kill()
            except OSError:
                pass
            process.wait()
            raise RuntimeError("FFmpeg pipe closed while encoding segment") from exc

    # Streaming API: open → write frames one-by-one → close
    # Use this instead of encode_segment() to avoid buffering all frames
    # in RAM. Encoding runs in parallel with decoding. Much faster.

    def begin_segment(
        self,
        frame_shape: tuple,
        fps: float,
        camera_id: str = "cam_unknown",
        has_targets: bool = True,
        object_type: str = "unknown",
        source_path: str | None = None,
        encrypt: bool = False,
        encrypt_password: str | None = None,
        encrypt_key_file: str | None = None,
        audio_start_s: float = 0.0,
        mux_audio: bool = True,
    ) -> None:
        """Open an FFmpeg pipe and start a new streaming segment.

        Must be followed by one or more write_frame() calls and exactly
        one finish_segment() call. Raises if a segment is already open.

        Args:
            encrypt: If True, AES-256-GCM encrypt the .mp4 after encoding.
                     The plaintext is deleted; only the .mp4.enc file is kept.
            encrypt_password: Passphrase for PBKDF2 key derivation.
                              Mutually exclusive with encrypt_key_file.
            encrypt_key_file: Path to a raw 32-byte key file.
                              Mutually exclusive with encrypt_password.
        """
        if hasattr(self, "_stream_process") and self._stream_process is not None:
            raise RuntimeError("begin_segment() called while a segment is already open")

        h, w = frame_shape[:2]
        crf = self.foreground_crf if has_targets else self.background_crf
        timestamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
        output_path = _unique_segment_path(self.output_dir, camera_id, timestamp, self.mode)

        # Build codec-specific output kwargs (extracted to a helper in R4
        # Phase 2 so the long-GOP / capped-CRF / NVENC handling is shared and
        # unit-testable). Filters (denoise + activity-grid addroi) ride along
        # in "vf"; the ROI rectangles were learned from the PREVIOUS segments'
        # boxes, so the first segment always encodes at full quality.
        out_kwargs = self._build_output_kwargs(crf, fps)
        out_kwargs["metadata"] = self._file_tag(self.codec, crf)
        vf = self._build_vf(w, h)
        if vf:
            out_kwargs["vf"] = vf
        self._on_segment_opened()

        _ffmpeg_args = (
            ffmpeg
            .input(
                "pipe:0",
                format="rawvideo",
                pix_fmt="bgr24",
                s=f"{w}x{h}",
                framerate=fps,
            )
            .output(str(output_path), **out_kwargs)
            .overwrite_output()
            .compile(cmd=ffmpeg_path())
        )
        process = _ffmpeg_pipe_process(_ffmpeg_args)

        self._stream_process     = process
        self._stream_path        = output_path
        # Guard this path from retention while it is open (R4 Phase 3 review).
        if _active_outputs is not None:
            _active_outputs.mark_active(output_path)
        self._stream_timestamp   = timestamp
        self._stream_camera_id   = camera_id
        self._stream_fps         = fps if fps and fps > 0 else 30.0
        self._stream_object_type = object_type
        self._stream_frame_count = 0
        self._stream_roi_count   = 0
        self._stream_has_targets = has_targets
        self._stream_crf = crf
        # Boxes that are not burned in are kept beside the clip. Never for a
        # locked clip: the sidecar would be readable without the password.
        self._stream_box_track = (None if encrypt
                                  else box_track.BoxTrackWriter(output_path, w, h, self._stream_fps))
        self._stream_sharpness_scores: list = []
        self._stream_source_path = source_path  # for audio mux after finish
        # Where this segment's first frame sits in the source, so the muxed
        # audio starts there instead of at second 0.
        self._stream_audio_start_s = max(0.0, float(audio_start_s or 0.0))
        # Modes that drop frames cannot keep audio in sync, so they skip it.
        self._stream_mux_audio = bool(mux_audio)

        # Encryption: store params, apply in finish_segment after file is written
        self._stream_encrypt          = encrypt
        self._stream_encrypt_password = encrypt_password
        self._stream_encrypt_key_file = encrypt_key_file

    def write_frame(
        self,
        frame: np.ndarray,
        boxes: list[tuple[int, int, int, int]] | None = None,
        background_frame: np.ndarray | None = None,
        object_only: bool = False,
        mode_label: str = "",
        draw_roi_boxes: bool | None = None,
        measure_sharpness: bool = True,
        compress_background: bool = False,
        labels: list[str] | None = None,
        time_text: str | None = None,
        unlisted: set[int] | None = None,
    ) -> None:
        """Write one frame to the open streaming segment.

        Applies mode compositing, ROI boxes, and corner overlay exactly as
        encode_segment() does, but one frame at a time so no frame buffer
        is needed in the calling code.

        ``unlisted`` are positions in ``boxes`` whose pixels are kept like any
        other but which are not drawn or recorded as boxes.
        """
        if self._stream_process is None:
            raise RuntimeError("write_frame() called before begin_segment()")

        if boxes is None:
            boxes = []

        h, w = frame.shape[:2]
        burn = self.draw_roi_boxes if draw_roi_boxes is None else draw_roi_boxes
        shown, shown_labels = _listed_boxes(boxes, labels, unlisted)
        frame_out = self._render_frame(
            frame, boxes,
            object_only=object_only,
            background_frame=background_frame,
            compress_background=compress_background,
            draw_boxes=burn,
            drawn=(shown, shown_labels),
            mode_label=mode_label,
            elapsed_s=int(self._stream_frame_count / self._stream_fps),
            labels=labels,
            time_text=time_text,
        )

        if measure_sharpness and boxes:
            # Lazy: surveillance.telemetry.metrics pulls in scikit-image.
            from surveillance.telemetry.metrics import compute_sharpness  # type: ignore
            for bx, by, bw, bh in boxes:
                x1, y1 = max(0, bx), max(0, by)
                x2, y2 = min(w, bx + bw), min(h, by + bh)
                if x2 > x1 and y2 > y1:
                    self._stream_sharpness_scores.append(
                        compute_sharpness(frame[y1:y2, x1:x2])
                    )

        # Teach the activity grid where motion happens this session, so the
        # NEXT segment's addroi degrades only long-static cells.
        if self.roi_qp:
            self._note_roi_activity(boxes, w, h)

        # Writing the array's buffer skips the full-frame copy tobytes() makes.
        self._stream_process.stdin.write(np.ascontiguousarray(frame_out))
        track = getattr(self, "_stream_box_track", None)
        if not burn and track is not None:
            track.add(self._stream_frame_count, shown, shown_labels)
        self._stream_frame_count += 1
        self._stream_roi_count   += len(boxes)
        if boxes:
            self._stream_has_targets = True

    def abort_segment(self) -> None:
        """Kill the FFmpeg process immediately, discarding the current segment.

        Safe to call from any thread. Used by the stop handler to unblock
        a finish_segment() call that is waiting for FFmpeg to flush output.
        """
        proc = self._stream_process
        if proc is None:
            return
        # ValueError: another thread may be mid-write on the same pipe.
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            proc.kill()
        except OSError:
            pass
        # The partial file has no index and never gets finish_segment's cleanup,
        # so release the retention guard and drop it here. _stream_path stays set
        # for a finish_segment that is still unwinding on another thread.
        self._stream_process = None
        partial = self._stream_path
        if getattr(self, "_stream_box_track", None) is not None:
            self._stream_box_track.discard()
        if _active_outputs is not None:
            _active_outputs.mark_done(partial)
        if partial is not None:
            try:
                Path(partial).unlink(missing_ok=True)
            except OSError:
                pass

    def finish_segment(
        self,
        timeout: float = 30.0,
        object_classes: str | None = None,
        dominant_color: str | None = None,
        scene_type: str = "unknown",
        time_of_day: str | None = None,
        vehicle_count: int = 0,
        person_count: int = 0,
        pose_verified_person_count: int = 0,
        detection_times: str | None = None,
    ) -> dict:
        """Close the FFmpeg pipe, save DB record, and return segment metadata.

        Args:
            timeout: Seconds to wait for FFmpeg to exit before force-killing.
                     Default 30s is generous; real encodes finish in <5s.

        Returns the same dict as encode_segment():
          file_path, avg_sharpness, sharpness_label
        """
        if self._stream_process is None:
            raise RuntimeError("finish_segment() called without a matching begin_segment()")

        # Keep the in-flight retention guard on this path until EVERYTHING that
        # touches it (encode, audio mux, encryption) is done, on every exit
        # path (R4 Phase 3 review). Cleared in the finally at the end.
        _guarded_output = self._stream_path
        _boxes = getattr(self, "_stream_box_track", None)
        try:
            result = self._finish_segment_inner(
                timeout, object_classes, dominant_color, scene_type,
                time_of_day, vehicle_count, person_count,
                pose_verified_person_count, detection_times)
            if _boxes is not None:
                _boxes.close()
            return result
        except BaseException:
            if _boxes is not None:
                _boxes.discard()
            raise
        finally:
            if _active_outputs is not None:
                _active_outputs.mark_done(_guarded_output)

    def _finish_segment_inner(
        self,
        timeout: float,
        object_classes,
        dominant_color,
        scene_type,
        time_of_day,
        vehicle_count,
        person_count,
        pose_verified_person_count=0,
        detection_times=None,
    ) -> dict:
        proc = self._stream_process
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass

        try:
            return_code = proc.wait(timeout=timeout)
        except Exception:
            # Broad on purpose: whatever went wrong, the segment must be closed
            # out below or the next begin_segment() refuses to start.
            log.warning("FFmpeg did not exit within %.0fs. Killing process.", timeout)
            try:
                proc.kill()
                proc.wait()
            except OSError:
                pass
            self._stream_process = None
            raise RuntimeError(
                f"FFmpeg timed out encoding segment {self._stream_timestamp}. "
                "The output file may be incomplete."
            )

        output_path = self._stream_path
        self._stream_process = None

        if return_code != 0:
            raise RuntimeError(f"FFmpeg failed (exit {return_code}) for segment {self._stream_timestamp}")

        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError(f"FFmpeg produced no output for segment {self._stream_timestamp}")

        # The pipe carries video only; re-attach the source's audio.
        if self._stream_source_path and getattr(self, "_stream_mux_audio", True):
            self._mux_audio_from_source(output_path, self._stream_source_path,
                                        start_s=getattr(self, "_stream_audio_start_s", 0.0))

        file_size = output_path.stat().st_size
        duration  = self._stream_frame_count / self._stream_fps

        scores = self._stream_sharpness_scores
        if scores:
            from surveillance.telemetry.metrics import estimate_perceptual_resolution  # type: ignore
            avg_sharpness = round(sum(scores) / len(scores), 1)
            sharpness_label = estimate_perceptual_resolution(avg_sharpness)
        else:
            avg_sharpness = None
            sharpness_label = None

        final_path = output_path
        if self._stream_encrypt:
            enc_path = self._encrypt_output(output_path)
            if enc_path is not None:
                final_path = enc_path
                file_size = enc_path.stat().st_size

        insert_segment(
            timestamp       = self._stream_timestamp,
            camera_id       = self._stream_camera_id,
            target_detected = self._stream_has_targets,
            roi_count       = self._stream_roi_count,
            file_size       = file_size,
            duration        = duration,
            file_path       = str(final_path),   # .mp4.enc when encrypted
            object_type     = self._stream_object_type,
            avg_sharpness   = avg_sharpness,
            sharpness_label = sharpness_label,
            object_classes  = object_classes,
            dominant_color  = dominant_color,
            scene_type      = scene_type,
            time_of_day     = time_of_day,
            vehicle_count   = vehicle_count,
            person_count    = person_count,
            pose_verified_person_count = pose_verified_person_count,
            detection_times = detection_times,
            mode            = self.mode,
            codec           = self.codec,
            codec_requested = self.codec_requested,
            crf             = self._stream_crf,
            db_path         = self.db_path,
        )

        return {
            "file_path":       str(final_path),
            "avg_sharpness":   avg_sharpness,
            "sharpness_label": sharpness_label,
            "encrypted":       final_path.suffix == ".enc",
        }

    def _encrypt_output(self, output_path: Path) -> Path | None:
        """AES-encrypt the finished segment; None means it stays plaintext.

        Runs after the audio mux so the final .mp4 is what gets locked, and
        encrypt_file deletes the plaintext. Every failure keeps the plaintext
        (never lose footage) and is counted in encryption_failures.
        """
        if not _CRYPTO_AVAILABLE:
            log.warning(
                "encrypt=True but the `cryptography` package is not installed. "
                "Segment %s will not be encrypted. "
                "Install it with: pip install cryptography",
                output_path.name,
            )
            self.encryption_failures += 1
            return None

        raw_key: bytes | None = None
        if self._stream_encrypt_key_file:
            try:
                with open(self._stream_encrypt_key_file, "rb") as kf:
                    raw_key = kf.read()
            except OSError as exc:
                log.warning(
                    "Could not read key file %s: %s. Segment will not be encrypted.",
                    self._stream_encrypt_key_file, exc,
                )

        if self._stream_encrypt_password is None and raw_key is None:
            log.warning(
                "encrypt=True but neither password nor valid key file provided. "
                "Segment %s will not be encrypted.",
                output_path.name,
            )
            self.encryption_failures += 1
            return None

        try:
            enc_path = _encrypt_file(
                output_path,
                password=self._stream_encrypt_password,
                key=raw_key,
                delete_original=True,
            )
        except Exception as exc:  # any crypto/IO failure: keep the plaintext
            log.warning(
                "Encryption failed for %s: %s. Keeping plaintext output.",
                output_path.name, exc,
            )
            self.encryption_failures += 1
            return None
        log.info("Encrypted segment -> %s", enc_path.name)
        return enc_path


    def encode_frame_sequence(
        self,
        input_path: str,
        regions_per_frame: list[list[ForegroundRegion]],
        camera_id: str = "cam_unknown",
        segment_duration_s: int = 60,
    ) -> str:
        """
        Encode a video segment from a file path with ROI-aware compression.

        Kept for backward compatibility. New code should use encode_segment()
        which accepts raw numpy frames and avoids lossy intermediates.

        Args:
            input_path: Path to raw video segment file.
            regions_per_frame: ForegroundRegion lists, one per frame.
            camera_id: Camera identifier for output filename and DB row.
            segment_duration_s: Duration of this segment in seconds.

        Returns:
            Path to the compressed output MP4 file.
        """
        timestamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
        has_targets = any(len(r) > 0 for r in regions_per_frame)
        output_path = _unique_segment_path(self.output_dir, camera_id, timestamp, self.mode)

        crf = self.foreground_crf if has_targets else self.background_crf

        # Probe for audio once and cache the result.
        # Avoids a subprocess call per segment for sources that never have audio.
        if self._source_has_audio is None:
            self._source_has_audio = self._probe_has_audio(input_path)

        output_kwargs: dict = dict(vcodec="libx264", crf=crf, preset=self.preset,
                                   metadata=self._file_tag("libx264", crf))
        if self._source_has_audio:
            output_kwargs["acodec"] = "copy"

        (
            ffmpeg
            .input(input_path, protocol_whitelist="file,pipe")
            .output(str(output_path), **output_kwargs)
            .overwrite_output()
            .run(cmd=ffmpeg_path(), quiet=True)
        )

        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError(
                f"FFmpeg produced no output for {input_path}. "
                "Check that ffmpeg is installed and the input file is valid."
            )

        file_size = output_path.stat().st_size
        roi_count = sum(len(r) for r in regions_per_frame)

        insert_segment(
            timestamp=timestamp,
            camera_id=camera_id,
            target_detected=has_targets,
            roi_count=roi_count,
            file_size=file_size,
            duration=float(segment_duration_s),
            file_path=str(output_path),
            mode=self.mode,
            codec="libx264",
            codec_requested=self.codec_requested,
            crf=crf,
            db_path=self.db_path,
        )

        return str(output_path)

    def get_file_size(self, path: str) -> int:
        """Return file size in bytes, or 0 if the file does not exist."""
        p = Path(path)
        return p.stat().st_size if p.exists() else 0

    def _probe_has_audio(self, path: str) -> bool:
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

    def _mux_audio_from_source(self, video_path: Path, source_path: str,
                               start_s: float = 0.0) -> None:
        """Re-attach source_path's audio to the video-only video_path, in place.

        The frame pipe carries video only. The audio probe is cached per
        session. AAC 128k because browsers play it inline without extra codecs.
        On any failure the video-only output is kept.
        """
        if "://" in str(source_path):
            # A live URL (RTSP, HTTP, RTMP) cannot be reopened later and seeked
            # to a past moment: the new connection starts at "now", so the
            # audio would be from the wrong time or missing. Keep video only.
            log.debug("No audio muxed for %s: the source is a live stream", video_path.name)
            return

        if self._source_has_audio is None:
            self._source_has_audio = self._probe_has_audio(source_path)

        if not self._source_has_audio:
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

    def get_storage_report(self) -> dict:
        """
        Return aggregate statistics from the metadata index.

        Uses get_connection() and a context manager so the connection is
        always closed even if the query raises.

        Returns:
            Dict with keys: total_segments, total_bytes, total_gb,
            segments_with_targets, total_roi_detections, total_duration_hours.
        """
        with get_connection(self.db_path) as conn:
            cursor = conn.execute(
                """
                SELECT
                    COUNT(*)                 AS total_segments,
                    COALESCE(SUM(file_size), 0)   AS total_bytes,
                    COALESCE(SUM(target_detected), 0) AS segments_with_targets,
                    COALESCE(SUM(roi_count), 0)   AS total_roi_detections,
                    COALESCE(SUM(duration),  0.0) AS total_duration_s
                FROM segments
                """
            )
            row = cursor.fetchone()

        return {
            "total_segments":       row[0],
            "total_bytes":          row[1],
            "total_gb":             round(row[1] / 1e9, 3),
            "segments_with_targets": row[2],
            "total_roi_detections": row[3],
            "total_duration_hours": round(row[4] / 3600, 2),
        }
