"""
src/surveillance/server/services/hls_runner.py

Annotated HLS live-streaming worker, extracted from surveillance/server/app.py (TASK 1.2).

Pipeline: cv2.VideoCapture -> BackgroundSubtractor -> green ROI rectangles +
corner overlay -> FFmpeg stdin (rawvideo bgr24) -> .m3u8 + .ts that Flask
serves and hls.js plays in the browser. Frames are annotated in Python before
encoding so the live stream shows the same boxes as the demo output.

This module owns the rebindable process/thread handles (_hls_process /
_hls_thread / _hls_stop_event). surveillance.server.app re-exports them through the
_ForwardingModule seam so the /api/hls/* routes (still in app.py until TASK
1.3) and the test suite (which sets gui_module._hls_process = None) read and
write the live values here.

Imports surveillance.server.state (the shared HLS dict, lock, and latency deques),
surveillance.server.logging_setup, and surveillance.engine.compression.roi_encoder.

Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - hls-runner extraction).
"""

import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import cv2

from surveillance.server.state import (
    _hls_lock, _hls_state, _hls_frame_ts_dq, _hls_segment_latencies,
)
from surveillance.server.logging_setup import log
from surveillance.server.security.path_safety import redact_input_source
from surveillance.telemetry.redact import scrub_url_credentials

from surveillance.engine.compression.roi_encoder import draw_corner_overlay
from surveillance.media.ffmpeg import ffmpeg_path
from surveillance.config import (HLS_IDLE_TIMEOUT_S, HLS_LIST_SIZE, HLS_SEGMENT_SECONDS,
                    HLS_STARTUP_GRACE_S)

# Rebindable FFmpeg process / annotator thread / stop-event handles. Forwarded
# from surveillance.server.app so the routes and tests share one live value.
_hls_process: subprocess.Popen | None = None
_hls_thread: threading.Thread | None = None
_hls_stop_event: threading.Event | None = None


_CAMERA_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_LIVE_SOURCE_RE = re.compile(r"^(\d+|(rtsps?|rtmp|https?)://.*)$", re.I)


def _owns_slot(stop_event) -> bool:
    """True when this run still owns the single stream slot.

    /api/hls/stop frees the slot at once, but the old annotator thread can sit
    in a blocked cap.read() for seconds. If a new stream claimed the slot in
    that window, the old thread must not mark it stopped or write its error.
    """
    return _hls_stop_event is None or _hls_stop_event is stop_event


def _set_error(stop_event, error: str) -> None:
    """Record ``error`` unless a newer stream owns the slot or one is already set."""
    with _hls_lock:
        if _owns_slot(stop_event):
            _hls_state["error"] = _hls_state.get("error") or error


def _end_slot(stop_event, error: str | None = None) -> None:
    """Record ``error`` (if any) and release the slot, only for the owning run."""
    with _hls_lock:
        if not _owns_slot(stop_event):
            return
        if error:
            _hls_state["error"] = _hls_state.get("error") or error
        _hls_state["running"] = False


def _hls_dir_for(camera_id: str, output_dir: str) -> Path:
    """The HLS folder for one camera. Raises ValueError for an unsafe id.

    Callers mkdir this folder and delete *.ts and *.m3u8 in it, so an id like
    "../../x" or an absolute path must never get through, whatever the route
    already checked.
    """
    if not _CAMERA_ID_RE.fullmatch(str(camera_id or "")):
        raise ValueError(f"invalid camera_id: {camera_id!r}")
    base = (Path(output_dir).resolve() / "hls")
    hls_dir = (base / camera_id).resolve()
    if hls_dir.parent != base:
        raise ValueError(f"invalid camera_id: {camera_id!r}")
    return hls_dir


def _watch_first_segment(hls_dir: Path, launch_time: float, stop_event=None) -> None:
    deadline = launch_time + 30.0
    while time.time() < deadline:
        if stop_event is not None and stop_event.is_set():
            return
        if any(hls_dir.glob("*.ts")):
            latency = round(time.time() - launch_time, 2)
            with _hls_lock:
                _hls_state["ingest_latency_s"] = latency
            log.info(f"HLS: first segment appeared in {latency}s")
            return
        time.sleep(0.25)
    log.warning("HLS: first segment not seen within 30 s; latency unknown")


def _watch_segment_latency(
    hls_dir: Path,
    seg_fps: float,
    seg_duration_s: float,
    stop: threading.Event,
) -> None:
    seen: set[str] = set()
    # Initial snapshot of any pre-existing .ts files (defensive - start()
    # already deletes stale chunks, but skip if any survive).
    try:
        for p in hls_dir.glob("*.ts"):
            seen.add(p.name)
    except OSError:
        pass

    # Estimate frames per segment from the negotiated FPS. Clamp so weird
    # camera streams that report fps=120 don't drain the queue too fast.
    frames_per_seg = max(1, int(round(seg_duration_s * max(1.0, min(seg_fps, 60.0)))))
    log.info(
        f"HLS: latency watcher armed (~{frames_per_seg} frames/segment, "
        f"window={_hls_state.get('latency_window', 20)})"
    )

    while not stop.is_set():
        try:
            # mtime-sorted so we process segments in the order FFmpeg wrote them
            ts_files = sorted(
                (p for p in hls_dir.glob("*.ts") if p.name not in seen and p.is_file()),
                key=lambda p: p.stat().st_mtime,
            )
        except OSError:
            ts_files = []

        for p in ts_files:
            seen.add(p.name)
            try:
                seg_written_time = p.stat().st_mtime
            except OSError:
                seg_written_time = time.time()

            # Pop ~frames_per_seg oldest frame-read timestamps, or whatever
            # is there: FFmpeg can flush the first segment early. The
            # IndexError guard keeps the watcher alive if a writer ever
            # touches the deque without holding _hls_lock.
            popped: list[float] = []
            with _hls_lock:
                n = min(frames_per_seg, len(_hls_frame_ts_dq))
                for _ in range(n):
                    try:
                        popped.append(_hls_frame_ts_dq.popleft())
                    except IndexError:
                        break

            if not popped:
                # No frame timestamps queued for this segment - happens
                # if we missed the .ts notification window. Skip silently
                # rather than poison the average with bogus data.
                continue

            # Median age = the typical frame's time-to-playable. Using the
            # median (not the mean) is robust against the first/last frame
            # outliers that bracket each segment's flush window.
            popped.sort()
            median_ts = popped[len(popped) // 2]
            latency = max(0.0, seg_written_time - median_ts)

            with _hls_lock:
                _hls_segment_latencies.append(latency)
                avg = sum(_hls_segment_latencies) / len(_hls_segment_latencies)
                _hls_state["latency_last_s"]  = round(latency, 3)
                _hls_state["latency_avg_s"]   = round(avg, 3)
                _hls_state["latency_samples"] = len(_hls_segment_latencies)

        # Cap the seen-set so a long-running stream with delete_segments
        # doesn't grow it unbounded. 256 entries × ~12 chars ≈ trivial.
        if len(seen) > 256:
            seen = set(sorted(seen)[-128:])

        # Poll twice per chunk; FFmpeg writes a new .ts every seg_duration_s.
        stop.wait(timeout=max(0.25, seg_duration_s / 2.0))


def _hls_idle_watchdog(stop: threading.Event, started: float) -> None:
    while not stop.wait(timeout=5.0):
        with _hls_lock:
            if not _hls_state.get("running"):
                return
            last = _hls_state.get("last_segment_fetch")
        now = time.monotonic()
        if last is None:
            # Nobody has fetched a segment yet. Allow a generous grace for
            # RTSP connect + warmup + the client's own playlist polling.
            if now - started > HLS_STARTUP_GRACE_S:
                log.info(
                    f"HLS: no client fetched a segment within "
                    f"{HLS_STARTUP_GRACE_S}s of start; stopping the stream "
                    "so the slot is not held.")
                stop.set()
                return
        elif now - last > HLS_IDLE_TIMEOUT_S:
            log.info(
                f"HLS: no segment fetched for {HLS_IDLE_TIMEOUT_S}s; "
                "stopping the abandoned stream.")
            stop.set()
            return


def _build_hls_ffmpeg_cmd(w: int, h: int, fps: float, gop: int, playlist: Path) -> list:
    """The FFmpeg command that reads raw bgr24 frames on stdin and writes the HLS playlist.

    Keyframe cadence (-g, keyint_min) must match the segment length and the output
    chroma must be yuv420p so Android decoders can play it; see the comments below.
    """
    return [
        ffmpeg_path(), "-y",
        # The error file lives as long as the stream. Without these FFmpeg
        # writes a progress line twice a second into it, so a long stream
        # grew a temp file without bound.
        "-nostats", "-loglevel", "error",
        "-f", "rawvideo",
        "-pix_fmt", "bgr24",
        "-s", f"{w}x{h}",
        "-r", str(fps),
        "-i", "pipe:0",
        # libx264 with yuv420p needs even sides, and a camera can report 853x480.
        "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-tune", "zerolatency",
        # Output chroma MUST be forced. The input is bgr24 (full chroma), so
        # FFmpeg auto-selects yuv444p for libx264 and emits High 4:4:4
        # Predictive. No Android MediaCodec decoder handles 4:4:4 and ExoPlayer
        # ships no software H.264 fallback, so the mobile LIVE tab cannot decode
        # it at all. yuv420p yields a baseline-compatible stream that plays
        # everywhere, and it is what the rest of the codebase already emits
        # (roi_encoder, demo/video_writer).
        "-pix_fmt", "yuv420p",
        "-g", str(gop),
        "-keyint_min", str(gop),
        "-sc_threshold", "0",     # no scene-cut IDRs: keep segments even
        "-an",
        "-f", "hls",
        "-hls_time", str(HLS_SEGMENT_SECONDS),
        "-hls_list_size", str(HLS_LIST_SIZE),
        "-hls_flags", "delete_segments",
        str(playlist),
    ]


def _open_capture(input_source: str):
    """Open the stream or file. Returns (cap, None) or (None, error_message).

    A digit string is a camera index. RTSP URLs get their own connect timeout
    because cv2 ignores CAP_PROP_OPEN_TIMEOUT_MSEC on the pip build.
    """
    try:
        cap_src = int(input_source)
    except ValueError:
        cap_src = input_source

    is_rtsp = isinstance(cap_src, str) and cap_src.lower().startswith("rtsp://")
    CONNECT_TIMEOUT = 10  # seconds

    # cv2.VideoCapture.open() blocks until the OS-level RTSP timeout fires
    # (~30s on Windows with pip opencv-python).  CAP_PROP_OPEN_TIMEOUT_MSEC is
    # silently ignored on that build, so we enforce our own timeout by running
    # the open() call in a daemon thread and giving up after CONNECT_TIMEOUT
    # seconds.  The leaked thread will eventually exit on its own.
    _cap_holder: list = [None]
    _cap_opened: list = [False]
    _open_done = threading.Event()

    def _do_open():
        c = cv2.VideoCapture()
        # A no-op on the pip build (see above) but honoured by others.
        c.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, CONNECT_TIMEOUT * 1000)
        c.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000)
        ok = c.open(cap_src)
        _cap_holder[0] = c
        _cap_opened[0] = ok
        _open_done.set()

    if is_rtsp:
        log.info(f"HLS: connecting to RTSP stream ({CONNECT_TIMEOUT}s timeout)…")
        _open_thread = threading.Thread(target=_do_open, daemon=True)
        _open_thread.start()
        if not _open_done.wait(timeout=CONNECT_TIMEOUT):
            # Timeout fired before cv2 returned. The thread is still blocked
            # in the OS network stack and we cannot kill it; it will
            # self-terminate when the 30s OS timeout fires in the background.
            err = (f"RTSP connection timed out after {CONNECT_TIMEOUT}s "
                   f"server unreachable or stream not found: {redact_input_source(input_source)}")
            log.error(f"HLS: {err}")
            return None, err
    else:
        _do_open()

    cap = _cap_holder[0]
    if cap is None or not _cap_opened[0] or not cap.isOpened():
        err = f"Could not open input: {redact_input_source(input_source)}"
        log.error(f"HLS: {err}")
        return None, err
    return cap, None


def _probe_frame_size(cap, stop_event: threading.Event):
    """Frame width, height and fps of an open capture.

    Returns (w, h, fps, first_frame, outcome). outcome is "ok", "stopped" (the
    stop event fired while probing) or "failed" (no frame in 30 reads); the cap
    is released for the last two. VideoCapture.get() reports 0x0 for RTSP until
    the first frame arrives, so in that case one frame is read to learn the real
    size and handed back as first_frame so it is not lost. An fps outside
    (0, 120] becomes 25.
    """
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS)

    first_frame = None
    if w == 0 or h == 0:
        log.info("HLS: frame dimensions unknown from stream header. Reading first frame…")
        for _ in range(30):        # try up to 30 frames (handles buffered RTSP)
            if stop_event.is_set():
                cap.release()
                return w, h, fps, first_frame, "stopped"
            ret, first_frame = cap.read()
            if ret and first_frame is not None:
                h, w = first_frame.shape[:2]
                break
        else:
            cap.release()
            return w, h, fps, first_frame, "failed"

    if fps <= 0 or fps > 120:
        fps = 25.0
    return w, h, fps, first_frame, "ok"


def _hls_annotator_thread(
    input_source: str,
    hls_dir: Path,
    mode_label: str,
    stop_event: threading.Event,
) -> None:
    """Background thread: annotate frames with ROI boxes then pipe to FFmpeg.

    Pipeline:
        cv2.VideoCapture  →  BackgroundSubtractor  →  green ROI rectangles
        + corner overlay  →  proc.stdin (rawvideo bgr24)  →  FFmpeg HLS muxer

    Whatever happens inside, the slot is released and the reason recorded:
    the route set running=True before this thread started, and a crash that
    skipped the reset would make every later start return 409.
    """
    try:
        _hls_annotator_body(input_source, hls_dir, mode_label, stop_event)
    except Exception as exc:  # noqa: BLE001 - any setup or loop failure ends the stream
        log.error("HLS annotator failed: %s", exc, exc_info=True)
        _end_slot(stop_event, scrub_url_credentials(str(exc)))
    finally:
        stop_event.set()
        _end_slot(stop_event)


def _ffmpeg_stderr_tail(err_file) -> str:
    """Last non-empty line FFmpeg wrote, for the UI's error message."""
    try:
        err_file.seek(0)
        lines = err_file.read().decode("utf-8", "replace").strip().splitlines()
    except (OSError, ValueError):
        return ""
    return scrub_url_credentials(lines[-1].strip()) if lines else ""


def _end_before_stream(outcome: str, input_source: str, stop_event) -> None:
    """Release the slot when the size probe stopped or failed."""
    error = (f"Could not determine frame size from: {redact_input_source(input_source)}"
             if outcome == "failed" else None)
    _end_slot(stop_event, error)
    if outcome == "failed":
        log.error("HLS: failed to read first frame for dimension detection")


def _launch_hls_ffmpeg(cmd, cap, stop_event):
    """Start FFmpeg reading rawvideo on stdin. Returns (proc, err_file).

    On failure the capture is released, the error recorded, the slot freed,
    and (None, None) returned.
    """
    err_file = tempfile.TemporaryFile()
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=err_file,
        )
    except OSError as exc:
        cap.release()
        err_file.close()
        msg = ("ffmpeg not found on PATH" if isinstance(exc, FileNotFoundError)
               else f"could not start ffmpeg: {exc}")
        _end_slot(stop_event, msg)
        return None, None
    return proc, err_file


def _fit_frame(frame, w: int, h: int):
    """``frame`` resized to the w x h FFmpeg was told to expect.

    A camera can renegotiate its resolution mid-stream; a frame of another
    size would desync the rawvideo pipe and garble everything after it.
    """
    if frame.shape[0] == h and frame.shape[1] == w:
        return frame
    return cv2.resize(frame, (w, h))


def _note_source_ended(stop_event, input_source: str) -> None:
    """A live source that stops yielding frames is a failure the operator should see."""
    if not stop_event.is_set() and _LIVE_SOURCE_RE.match(str(input_source)):
        _set_error(stop_event, "stream ended: no more frames from the source")


def _draw_motion_boxes(frame, regions, w: int, h: int) -> None:
    """Draw each foreground region as a green box, clipped to the frame."""
    for region in regions:
        x1 = max(0, region.x)
        y1 = max(0, region.y)
        x2 = min(w, region.x + region.w)
        y2 = min(h, region.y + region.h)
        if x2 > x1 and y2 > y1:
            cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)


def _finish_hls_ffmpeg(proc, err_file, pipe_broke: bool, stop_event) -> None:
    """Close FFmpeg's input, wait for it, and record why it ended badly."""
    try:
        proc.stdin.close()
    except Exception:
        pass
    # Let FFmpeg finish muxing its last segment.
    try:
        proc.wait(timeout=6)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    code = proc.returncode
    # A stop we asked for ends FFmpeg normally; anything else is a failure
    # the operator should see, with FFmpeg's own last word on why.
    if (code not in (0, None) or pipe_broke) and not stop_event.is_set():
        tail = _ffmpeg_stderr_tail(err_file)
        msg = f"ffmpeg exited with code {code}" + (f": {tail}" if tail else "")
        log.error("HLS: %s", msg)
        _set_error(stop_event, msg)
    err_file.close()


def _hls_annotator_body(
    input_source: str,
    hls_dir: Path,
    mode_label: str,
    stop_event: threading.Event,
) -> None:
    from surveillance.engine.motion.background_subtraction import BackgroundSubtractor

    cap, open_error = _open_capture(input_source)
    if open_error:
        _end_slot(stop_event, open_error)
        return

    log.info(f"HLS: connected to {redact_input_source(input_source)}")

    # ── resolve frame dimensions ──────────────────────────────────────────────
    # VideoCapture.get() returns 0x0 for RTSP streams until the first frame
    # arrives (the codec info isn't decoded yet). Read one frame to get real
    # dimensions, then seek back for files or just continue for live sources.
    w, h, fps, first_frame, outcome = _probe_frame_size(cap, stop_event)
    if outcome != "ok":
        _end_before_stream(outcome, input_source, stop_event)
        return

    log.info(f"HLS: stream dimensions {w}x{h} @ {fps:.1f} fps")

    # Built before FFmpeg starts, so a failure here leaves no orphan process.
    try:
        subtractor = BackgroundSubtractor(var_threshold=50)
    except Exception:
        cap.release()
        raise

    # ── start FFmpeg receiving rawvideo from stdin ────────────────────────────
    # Keyframe cadence must match the segment length: HLS can only cut a segment
    # at an IDR. Without an explicit -g, x264's default keyint of 250 governs,
    # so -hls_time was silently ignored and real segments ran ~10s at 25fps,
    # pushing live latency toward 30s and making /api/hls/latency meaningless.
    gop = max(1, int(round(HLS_SEGMENT_SECONDS * fps)))
    playlist = hls_dir / "playlist.m3u8"
    cmd = _build_hls_ffmpeg_cmd(w, h, fps, gop, playlist)

    # FFmpeg's stderr goes to a temp file (an undrained pipe could stall it)
    # so a failure can be shown instead of the stream silently stopping.
    proc, err_file = _launch_hls_ffmpeg(cmd, cap, stop_event)
    if proc is None:
        return

    global _hls_process
    ffmpeg_launch_time = time.time()
    with _hls_lock:
        _hls_process = proc
        _hls_state["stream_start_time"] = ffmpeg_launch_time
        _hls_state["ingest_latency_s"] = None

    # Ingest latency: how long FFmpeg takes to produce its first .ts segment.
    threading.Thread(
        target=_watch_first_segment,
        args=(hls_dir, ffmpeg_launch_time, stop_event),
        daemon=True,
        name="hls-latency-watcher",
    ).start()

    # ── Rolling end-to-end latency watcher (ROADMAP 5.1) ─────────────────────
    # Author: Bloodawn (KheivenD)
    #
    # Steady-state latency: from a frame coming off the camera to that frame
    # sitting inside a .ts chunk the browser can play. For hls_time=2 at 25 fps
    # a chunk holds 50 frames, so a typical frame waits about 1 s for its chunk
    # to flush. Each newly observed .ts is matched to a slice of frame-read
    # timestamps from `_hls_frame_ts_dq`, and the last
    # `_hls_state["latency_window"]` samples are averaged.
    threading.Thread(
        target=_watch_segment_latency,
        args=(hls_dir, fps, 2.0, stop_event),
        daemon=True,
        name="hls-segment-latency-watcher",
    ).start()

    # ── idle watchdog (M0.5) ──────────────────────────────────────────────────
    # There is ONE process-wide stream slot and a healthy camera never reaches
    # EOF, so a stream nobody watches (closed tab, phone off Wi-Fi) would pin
    # running=True and make every later /api/hls/start return 409. Setting
    # stop_event is enough: the frame loop's finally block does the teardown.
    threading.Thread(
        target=_hls_idle_watchdog,
        args=(stop_event, time.monotonic()),
        daemon=True,
        name="hls-idle-watchdog",
    ).start()

    # ── frame loop ────────────────────────────────────────────────────────────
    start_time = time.time()
    pipe_broke = False
    WARMUP_FRAMES = 30
    frame_num = 0

    try:
        while not stop_event.is_set():
            # Use the pre-read first_frame (from RTSP dimension probe) on
            # the first iteration so we don't skip a frame.
            if first_frame is not None:
                frame = first_frame
                first_frame = None
                ret = True
            else:
                ret, frame = cap.read()
            if not ret or frame is None:
                _note_source_ended(stop_event, input_source)
                break

            # Stamp the frame-read time for the latency watcher (ROADMAP 5.1).
            # Done as close to cap.read() as possible so the measured latency
            # reflects real ingest delay, not bg-subtraction or annotation work.
            # Author: Bloodawn (KheivenD)
            with _hls_lock:
                _hls_frame_ts_dq.append(time.time())

            frame = _fit_frame(frame, w, h)

            # Every frame feeds the background model, even during warm-up.
            mask = subtractor.apply(frame)

            if frame_num >= WARMUP_FRAMES:
                _draw_motion_boxes(frame, subtractor.get_foreground_regions(mask), w, h)
                elapsed = int(time.time() - start_time)
                draw_corner_overlay(frame, mode_label, elapsed)

            frame_num += 1

            try:
                # Hand FFmpeg the array's own buffer; tobytes() would copy the
                # whole frame first. cap.read() frames are C-contiguous.
                proc.stdin.write(frame)
            except (BrokenPipeError, OSError):
                pipe_broke = True
                break

    except Exception as exc:
        log.error(f"HLS annotator error: {exc}", exc_info=True)
        _set_error(stop_event, scrub_url_credentials(str(exc)))
    finally:
        cap.release()
        _finish_hls_ffmpeg(proc, err_file, pipe_broke, stop_event)
        _end_slot(stop_event)
        log.info("HLS annotator thread finished.")
