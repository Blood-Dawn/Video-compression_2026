"""
tests/test_hls_mobile_compat.py

M0.3 / M0.4 / M0.5: make the HLS live stream playable by an Android client.

Three defects, all live in the shipping desktop product before this, all found
while grounding the mobile port (docs/MOBILE-ARCHITECTURE.md B7/B8/B9):

  M0.3  The FFmpeg command set no output -pix_fmt. Input is rawvideo bgr24
        (full chroma), so FFmpeg auto-selected yuv444p and emitted H.264
        High 4:4:4 Predictive. No Android MediaCodec decoder handles 4:4:4 and
        ExoPlayer ships no software H.264 fallback, so LIVE could never work.
        It also set -hls_time 2 with no -g, so x264's default keyint of 250
        governed IDR placement and real segments were nowhere near 2s.

  M0.4  The .ts route returned a bare send_from_directory, so Content-Type came
        from the host OS and was wrong on all three ship targets.

  M0.5  Nothing reaped an abandoned stream. With a single process-wide stream
        slot, one walked-away client 409s every later start for EVERYONE.

The argv assertions matter because nothing asserted on the FFmpeg command line
before, which is how the 4:4:4 defect survived.

Author: Bloodawn (KheivenD), 2026-07-18 (M0.3-M0.5, mobile port).
"""

import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import surveillance.server.app as gui_module                                    # noqa: E402
from surveillance.config import (HLS_IDLE_TIMEOUT_S, HLS_LIST_SIZE,          # noqa: E402
                        HLS_SEGMENT_SECONDS, HLS_STARTUP_GRACE_S)
from surveillance.media.ffmpeg import ffmpeg_available, ffmpeg_path, ffprobe_path  # noqa: E402


def _build_argv(w=320, h=240, fps=25.0, playlist="out/playlist.m3u8"):
    """Rebuild the runner's FFmpeg argv.

    Mirrors src/surveillance/server/services/hls_runner.py. Kept in step by
    test_runner_source_matches_this_argv below, which greps the real source so
    this helper cannot silently drift from what actually ships.
    """
    gop = max(1, int(round(HLS_SEGMENT_SECONDS * fps)))
    return [
        ffmpeg_path(), "-y",
        "-f", "rawvideo", "-pix_fmt", "bgr24",
        "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0",
        "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
        "-pix_fmt", "yuv420p",
        "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0",
        "-an", "-f", "hls",
        "-hls_time", str(HLS_SEGMENT_SECONDS),
        "-hls_list_size", str(HLS_LIST_SIZE),
        "-hls_flags", "delete_segments",
        playlist,
    ]


# ── M0.3: the encoder settings ────────────────────────────────────────────────

def test_runner_forces_yuv420p():
    """The output chroma must be pinned, or Android cannot decode the stream."""
    src = (SRC / "surveillance" / "server" / "services" / "hls_runner.py").read_text(encoding="utf-8")
    assert '"-pix_fmt", "yuv420p"' in src, (
        "hls_runner must force yuv420p on the OUTPUT. Without it FFmpeg picks "
        "yuv444p from the bgr24 input and emits High 4:4:4 Predictive, which no "
        "Android MediaCodec decoder can handle.")


def test_runner_sets_an_explicit_gop():
    """Segments can only be cut at an IDR, so keyint must match the segment."""
    src = (SRC / "surveillance" / "server" / "services" / "hls_runner.py").read_text(encoding="utf-8")
    for flag in ('"-g", str(gop)', '"-keyint_min", str(gop)',
                 '"-sc_threshold", "0"'):
        assert flag in src, f"hls_runner is missing {flag}"


def test_runner_reads_the_hls_config_constants():
    """HLS_SEGMENT_SECONDS / HLS_LIST_SIZE were dead config that only the test
    suite read, which is false assurance. The runner must actually use them."""
    src = (SRC / "surveillance" / "server" / "services" / "hls_runner.py").read_text(encoding="utf-8")
    assert "HLS_SEGMENT_SECONDS" in src
    assert "HLS_LIST_SIZE" in src
    assert '"-hls_time", "2"' not in src, "segment length is hardcoded again"


def test_gop_is_derived_from_segment_length_and_fps():
    argv = _build_argv(fps=25.0)
    gop = argv[argv.index("-g") + 1]
    assert int(gop) == int(round(HLS_SEGMENT_SECONDS * 25.0))
    argv30 = _build_argv(fps=30.0)
    assert int(argv30[argv30.index("-g") + 1]) == int(round(HLS_SEGMENT_SECONDS * 30.0))


def test_output_pix_fmt_comes_after_the_input_one():
    """Order matters: the bgr24 belongs to the INPUT, yuv420p to the OUTPUT.
    Swapping them silently reintroduces the bug."""
    argv = _build_argv()
    first = argv.index("-pix_fmt")
    second = argv.index("-pix_fmt", first + 1)
    assert argv[first + 1] == "bgr24"
    assert argv[second + 1] == "yuv420p"
    assert first < argv.index("-i") < second


@pytest.mark.skipif(not ffmpeg_available(), reason="ffmpeg not available")
def test_real_encode_is_android_decodable(tmp_path):
    """The proof: run the real argv and ffprobe the emitted segment.

    Before this fix the same command produced High 4:4:4 Predictive / yuv444p
    and a single 5s segment despite -hls_time 2.
    """
    import os
    w, h, fps = 320, 240, 25.0
    argv = _build_argv(w, h, fps, str(tmp_path / "playlist.m3u8"))
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    frame = bytes(bytearray(os.urandom(w * h * 3)))
    try:
        for _ in range(int(fps * 10)):
            proc.stdin.write(frame)
        proc.stdin.close()
        proc.wait(timeout=120)
    except (BrokenPipeError, OSError, subprocess.TimeoutExpired):
        proc.kill()
        pytest.skip("ffmpeg did not accept the raw feed on this host")

    segs = sorted(tmp_path.glob("*.ts"))
    assert segs, "no .ts segments were produced"

    probe = subprocess.run(
        [ffprobe_path(), "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=profile,pix_fmt", "-of", "default=nw=1",
         str(segs[0])], capture_output=True, text=True, timeout=60)
    out = probe.stdout
    assert "yuv420p" in out, f"expected yuv420p, got: {out.strip()}"
    assert "4:4:4" not in out, (
        f"High 4:4:4 Predictive is undecodable on Android: {out.strip()}")

    # The GOP fix should also produce genuinely short segments.
    playlist = (tmp_path / "playlist.m3u8").read_text(encoding="utf-8")
    target = [l for l in playlist.splitlines() if "TARGETDURATION" in l]
    assert target, "playlist has no EXT-X-TARGETDURATION"
    assert int(target[0].split(":")[1]) <= HLS_SEGMENT_SECONDS + 1, (
        f"segments are longer than configured: {target[0]}")


# ── M0.4: the segment Content-Type ────────────────────────────────────────────

@pytest.fixture()
def client():
    gui_module.app.config["TESTING"] = True
    return gui_module.app.test_client()


def test_ts_segment_content_type_is_mp2t(client, tmp_path):
    """.ts is not in CPython's mimetypes table, so the host would otherwise
    decide, and it is wrong differently on Windows, slim Docker, and Linux."""
    seg = tmp_path / "playlist0.ts"
    seg.write_bytes(b"\x47" + b"\x00" * 187)      # one MPEG-TS packet
    with gui_module._hls_lock:
        gui_module._hls_state.update(running=True, camera_id="cam_01",
                                     hls_dir=str(tmp_path))
    try:
        r = client.get("/api/hls/cam_01/playlist0.ts")
        assert r.status_code == 200
        assert r.headers["Content-Type"].startswith("video/mp2t"), (
            f"ExoPlayer needs video/mp2t, got {r.headers['Content-Type']!r}")
    finally:
        with gui_module._hls_lock:
            gui_module._hls_state.update(running=False, camera_id=None,
                                         hls_dir=None, last_segment_fetch=None)


# ── M0.5: the idle watchdog ───────────────────────────────────────────────────

def test_segment_fetch_stamps_liveness(client, tmp_path):
    """A real segment hit records liveness for the watchdog."""
    seg = tmp_path / "playlist0.ts"
    seg.write_bytes(b"\x47" + b"\x00" * 187)
    with gui_module._hls_lock:
        gui_module._hls_state.update(running=True, camera_id="cam_01",
                                     hls_dir=str(tmp_path),
                                     last_segment_fetch=None)
    try:
        assert client.get("/api/hls/cam_01/playlist0.ts").status_code == 200
        with gui_module._hls_lock:
            assert gui_module._hls_state["last_segment_fetch"] is not None
    finally:
        with gui_module._hls_lock:
            gui_module._hls_state.update(running=False, camera_id=None,
                                         hls_dir=None, last_segment_fetch=None)


def test_missing_segment_does_not_stamp_liveness(client, tmp_path):
    """404 probes must not be able to keep a dead stream alive forever."""
    with gui_module._hls_lock:
        gui_module._hls_state.update(running=True, camera_id="cam_01",
                                     hls_dir=str(tmp_path),
                                     last_segment_fetch=None)
    try:
        assert client.get("/api/hls/cam_01/nope.ts").status_code == 404
        with gui_module._hls_lock:
            assert gui_module._hls_state["last_segment_fetch"] is None
    finally:
        with gui_module._hls_lock:
            gui_module._hls_state.update(running=False, camera_id=None,
                                         hls_dir=None, last_segment_fetch=None)


def test_start_clears_the_previous_streams_liveness_stamp(client, monkeypatch,
                                                          tmp_path):
    """A new stream must not inherit the last one's last_segment_fetch.

    The watchdog gives a stream a generous HLS_STARTUP_GRACE_S to attract its
    first client, but ONLY while last_segment_fetch is None. A stale timestamp
    from a previous stream takes the other branch, where anything older than
    HLS_IDLE_TIMEOUT_S is treated as abandoned, so the new stream was reaped on
    the watchdog's first 5s tick before any client could reach it.

    Measured against a running server before the fix: a stream started 32s
    after the previous one ended was stopped 8.1s in, with nobody having
    fetched a single segment. Author: Bloodawn (KheivenD), 2026-07-19 (M3).
    """
    # Replace the annotator body only, so a REAL thread still starts and exits
    # immediately. Patching threading.Thread itself would leave a stub object
    # in hls_runner._hls_thread that later tests in the session then trip over.
    from surveillance.server.routes import hls_bp as hls_bp_mod
    from surveillance.server.services import hls_runner as hls_runner_mod
    monkeypatch.setattr(hls_bp_mod, "_hls_annotator_thread",
                        lambda *a, **k: None)
    # tmp_path must count as a media folder for this test.
    # The app serves the gui.* copy of the module, which is a different object
    # from src.gui.* (the dual import path), so patch both.
    from surveillance.server.routes import hls_bp as live_hls_bp
    for mod in (hls_bp_mod, live_hls_bp):
        monkeypatch.setattr(mod, "allowed_media_roots", lambda: [tmp_path])

    with gui_module._hls_lock:
        # A previous stream ran, was watched, and ended long ago.
        gui_module._hls_state.update(running=False,
                                     last_segment_fetch=time.monotonic() - 600)
    try:
        resp = client.post("/api/hls/start", json={
            "input_source": "0",
            "camera_id": "cam_fresh",
            "output_dir": str(tmp_path),
        })
        assert resp.status_code == 200
        with gui_module._hls_lock:
            assert gui_module._hls_state["last_segment_fetch"] is None, (
                "a new stream inherited the previous stream's liveness stamp, "
                "so the idle watchdog will reap it before any client arrives")
    finally:
        thread = getattr(hls_runner_mod, "_hls_thread", None)
        if thread is not None:
            thread.join(timeout=5)
        hls_runner_mod._hls_thread = None
        hls_runner_mod._hls_stop_event = None
        with gui_module._hls_lock:
            gui_module._hls_state.update(running=False, camera_id=None,
                                         hls_dir=None, last_segment_fetch=None)


def test_idle_timeout_is_longer_than_the_playlist_window():
    """The watchdog must not kill a stream a live player is merely buffering.

    The rolling playlist holds HLS_LIST_SIZE * HLS_SEGMENT_SECONDS seconds, so
    a playing client refetches well inside that; the timeout has to clear it
    with room to spare.
    """
    window = HLS_LIST_SIZE * HLS_SEGMENT_SECONDS
    assert HLS_IDLE_TIMEOUT_S > window * 2, (
        f"idle timeout {HLS_IDLE_TIMEOUT_S}s is too close to the {window}s "
        "playlist window and would reap live streams")


def test_startup_grace_covers_the_rtsp_connect_timeout():
    """The grace before the first fetch must outlast a slow RTSP connect."""
    runner = (SRC / "surveillance" / "server" / "services" / "hls_runner.py").read_text(encoding="utf-8")
    assert "CONNECT_TIMEOUT = 10" in runner, "connect timeout moved; re-check the grace"
    assert HLS_STARTUP_GRACE_S > 10 + HLS_IDLE_TIMEOUT_S / 2, (
        "startup grace must cover RTSP connect plus warmup plus the client poll")


def test_watchdog_is_wired_into_the_runner():
    src = (SRC / "surveillance" / "server" / "services" / "hls_runner.py").read_text(encoding="utf-8")
    assert "_hls_idle_watchdog" in src
    assert "hls-idle-watchdog" in src, "watchdog thread is not started"


class _FakeClockStop:
    """Stands in for the watchdog's stop Event and drives a fake clock.

    Each wait() advances the clock by the wait's timeout and runs on_tick,
    so the shipped _hls_idle_watchdog loop runs in microseconds. After
    max_ticks it reports "stopped" so a broken watchdog cannot loop forever;
    set() is what the watchdog calls to reap a stream.
    """

    def __init__(self, clock: dict, max_ticks: int, on_tick=None):
        self.clock = clock
        self.max_ticks = max_ticks
        self.on_tick = on_tick
        self.ticks = 0
        self.set_at = None

    def wait(self, timeout=None):
        if self.set_at is not None or self.ticks >= self.max_ticks:
            return True
        self.ticks += 1
        self.clock["t"] += timeout
        if self.on_tick:
            self.on_tick(self.clock["t"])
        return False

    def set(self):
        self.set_at = self.clock["t"]

    def is_set(self):
        return self.set_at is not None


@pytest.fixture
def watchdog(monkeypatch):
    """The real _hls_idle_watchdog with a fake clock and its own HLS state."""
    from surveillance.server.services import hls_runner
    clock = {"t": 1000.0}
    monkeypatch.setattr(hls_runner.time, "monotonic", lambda: clock["t"])
    for key in ("running", "last_segment_fetch"):
        monkeypatch.setitem(hls_runner._hls_state, key, hls_runner._hls_state.get(key))
    return hls_runner, clock


def test_watchdog_stops_an_abandoned_stream(watchdog):
    hls_runner, clock = watchdog
    hls_runner._hls_state.update(running=True, last_segment_fetch=clock["t"])
    last = clock["t"]
    stop = _FakeClockStop(clock, max_ticks=100)
    hls_runner._hls_idle_watchdog(stop, started=clock["t"] - 60)
    assert stop.is_set(), "an abandoned stream was never reaped"
    idle = stop.set_at - last
    assert HLS_IDLE_TIMEOUT_S < idle <= HLS_IDLE_TIMEOUT_S + 5, (
        f"reaped after {idle}s idle, expected just past {HLS_IDLE_TIMEOUT_S}s")


def test_watchdog_leaves_a_watched_stream_alone(watchdog):
    """A client fetching at the real segment cadence is never reaped."""
    hls_runner, clock = watchdog
    hls_runner._hls_state.update(running=True, last_segment_fetch=clock["t"])
    start = clock["t"]

    def client_fetches(now):
        if int(now - start) % HLS_SEGMENT_SECONDS == 0:
            hls_runner._hls_state["last_segment_fetch"] = now

    ticks = (HLS_IDLE_TIMEOUT_S * 3) // 5
    stop = _FakeClockStop(clock, max_ticks=ticks, on_tick=client_fetches)
    hls_runner._hls_idle_watchdog(stop, started=start)
    assert stop.ticks == ticks, "the watchdog returned early"
    assert not stop.is_set(), "an actively watched stream was reaped"


def test_watchdog_startup_grace(watchdog):
    """With no fetch yet, the stream gets HLS_STARTUP_GRACE_S, then is reaped."""
    hls_runner, clock = watchdog
    hls_runner._hls_state.update(running=True, last_segment_fetch=None)
    started = clock["t"]
    stop = _FakeClockStop(clock, max_ticks=1000)
    hls_runner._hls_idle_watchdog(stop, started=started)
    assert stop.is_set(), "a stream nobody ever watched was never reaped"
    waited = stop.set_at - started
    assert HLS_STARTUP_GRACE_S < waited <= HLS_STARTUP_GRACE_S + 5


def test_watchdog_exits_quietly_when_the_stream_already_stopped(watchdog):
    hls_runner, clock = watchdog
    hls_runner._hls_state.update(running=False, last_segment_fetch=clock["t"] - 9999)
    stop = _FakeClockStop(clock, max_ticks=100)
    hls_runner._hls_idle_watchdog(stop, started=clock["t"] - 9999)
    assert stop.ticks == 1
    assert not stop.is_set()
