"""
Optional local RTSP server manager using MediaMTX (MIT-licensed).
https://github.com/bluenviron/mediamtx

Lets developers and demo operators run a local RTSP stream without any
external server or cloud dependency.  The binary is downloaded on first use
and cached in <project_root>/tools/mediamtx/.

Typical flow:
    mgr = RtspServerManager(tools_dir=Path("tools"))
    mgr.download()              # first time: pulls the right binary for the OS
    mgr.start()                 # starts mediamtx on rtsp://127.0.0.1:8554/
    mgr.push("highway.mp4")    # FFmpeg loops the file into rtsp://127.0.0.1:8554/live
    # point the HLS panel at rtsp://127.0.0.1:8554/live
    mgr.stop()                  # stops everything cleanly

Author: EGN 4950C Group 16
"""

import hashlib
import os
import platform
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from surveillance.media.ffmpeg import ffmpeg_path, LOCAL_INPUT_PROTOCOLS


MEDIAMTX_VERSION = "1.9.3"
_GITHUB_BASE = (
    f"https://github.com/bluenviron/mediamtx/releases/download/v{MEDIAMTX_VERSION}"
)
# SHA-256 of each v1.9.3 release archive, recorded from the GitHub release.
# Bump these together with MEDIAMTX_VERSION or the download is refused.
MEDIAMTX_SHA256 = {
    f"mediamtx_v{MEDIAMTX_VERSION}_windows_amd64.zip":
        "af2ce0dce3201e10c39dae4e6d8e52c983d6940b1fa0fdd7f3d16c87ac764626",
    f"mediamtx_v{MEDIAMTX_VERSION}_darwin_amd64.tar.gz":
        "935ed174245004b425a93f6b7c1eac52310d833d4ebbca041d0f19195291eaf6",
    f"mediamtx_v{MEDIAMTX_VERSION}_darwin_arm64.tar.gz":
        "562b7f8fe24d9005510efe1d15589119a2bf4e77e6a4d3fe35b1d3f55c75263c",
    f"mediamtx_v{MEDIAMTX_VERSION}_linux_amd64.tar.gz":
        "0b885dbfa4ef9c14cd00191c57d90d804255ff50403a28b85ceee7988c535b60",
    f"mediamtx_v{MEDIAMTX_VERSION}_linux_arm64v8.tar.gz":
        "f2f02109dd3d88773d7de5ae84385d41041bc9d60d0459eb6c61462cb2da0d1e",
    f"mediamtx_v{MEDIAMTX_VERSION}_linux_armv7.tar.gz":
        "387a84bf47a0c3066d0159f84c8b9ea1da73a0233b4fc67f22731bc8001a6f74",
}
_DOWNLOAD_TIMEOUT_S = 30
_CHUNK = 1 << 16
RTSP_PORT = 8554
# The address the server binds, and the one every URL must name: "localhost"
# resolves to ::1 first on Windows, where nothing listens and FFmpeg hangs.
RTSP_HOST = "127.0.0.1"
# How long start() waits for MediaMTX to open its port or exit.
_START_TIMEOUT_S = 5.0

# MediaMTX's built-in defaults listen on every interface and let any host
# publish or read, so the demo server is pinned to loopback and every other
# protocol is switched off. Re-check these keys when MEDIAMTX_VERSION changes.
_LOOPBACK_CONFIG = f"""\
logLevel: warn
api: no
metrics: no
pprof: no
playback: no
rtmp: no
hls: no
webrtc: no
srt: no
rtsp: yes
protocols: [tcp]
rtspAddress: {RTSP_HOST}:{RTSP_PORT}
authInternalUsers:
  - user: any
    ips: ['127.0.0.1', '::1']
    permissions:
      - action: publish
      - action: read
      - action: playback
paths:
  all_others:
"""
DEFAULT_STREAM = "live"


def _platform_asset() -> tuple[str, str]:
    """Return (archive_filename, executable_name) for the current platform/arch."""
    system = platform.system().lower()
    machine = platform.machine().lower()

    if machine in ("amd64", "x86_64"):
        arch = "amd64"
    elif machine in ("arm64", "aarch64"):
        arch = "arm64"
    elif "arm" in machine:
        arch = "armv7"
    else:
        arch = "amd64"  # safest fallback

    if system == "windows":
        # No Windows arm64 build is published; Windows on ARM runs amd64.
        return f"mediamtx_v{MEDIAMTX_VERSION}_windows_amd64.zip", "mediamtx.exe"
    elif system == "darwin":
        if arch == "armv7":
            arch = "amd64"
        return f"mediamtx_v{MEDIAMTX_VERSION}_darwin_{arch}.tar.gz", "mediamtx"
    else:  # linux and everything else
        if arch == "arm64":
            arch = "arm64v8"  # the release names its 64-bit ARM Linux build this way
        return f"mediamtx_v{MEDIAMTX_VERSION}_linux_{arch}.tar.gz", "mediamtx"


def _port_open() -> bool:
    """True if something accepts connections on the RTSP port."""
    try:
        with socket.create_connection(("127.0.0.1", RTSP_PORT), timeout=0.2):
            return True
    except OSError:
        return False


def _wait_until_listening(proc: subprocess.Popen) -> bool:
    """Wait for a new server. False if it exited, True once it listens (or is
    still alive when the wait runs out, as on a slow first launch)."""
    deadline = time.monotonic() + _START_TIMEOUT_S
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        if _port_open():
            return True
        time.sleep(0.05)
    return proc.poll() is None


def _last_log_line(log_path: Path) -> str:
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return ""
    return next((line.strip() for line in reversed(lines) if line.strip()), "")


class DownloadIntegrityError(RuntimeError):
    """The downloaded archive is not the one pinned in MEDIAMTX_SHA256."""


def _fetch_verified(url: str, dest: Path, expected_sha256: str,
                    progress: Callable[[int], None] | None = None) -> None:
    """Download ``url`` to ``dest`` only if its SHA-256 matches.

    Streams to ``dest.part`` with a socket timeout, so a stalled server
    raises instead of hanging the worker forever; the part file is removed
    on any failure and ``dest`` appears only after the hash matched.
    """
    part = dest.with_name(dest.name + ".part")
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(url, timeout=_DOWNLOAD_TIMEOUT_S) as resp, \
                open(part, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = resp.read(_CHUNK)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress and total > 0:
                    progress(min(100, done * 100 // total))
        actual = digest.hexdigest()
        if actual != expected_sha256:
            raise DownloadIntegrityError(
                f"{dest.name}: SHA-256 {actual} does not match the pinned value"
            )
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)


class UnsafeArchiveError(ValueError):
    """An archive member would land outside the extraction folder, or is a
    link or special file."""


# A MediaMTX release is about 20 MB in 3 files. These ceilings stop a zip or
# tar bomb from filling the disk if a release were ever tampered with.
_MAX_ARCHIVE_MEMBERS = 100
_MAX_ARCHIVE_BYTES = 500 * 1024 * 1024


def _check_archive_size(count: int, total: int) -> None:
    if count > _MAX_ARCHIVE_MEMBERS:
        raise UnsafeArchiveError(f"archive holds {count} files (limit {_MAX_ARCHIVE_MEMBERS})")
    if total > _MAX_ARCHIVE_BYTES:
        raise UnsafeArchiveError(f"archive expands to {total} bytes (limit {_MAX_ARCHIVE_BYTES})")


def _check_member_name(dest: Path, name: str) -> None:
    """Raise unless ``name`` extracts to a path strictly inside ``dest``."""
    if not name or "\x00" in name:
        raise UnsafeArchiveError(f"bad member name {name!r}")
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) > 1 and normalized[1] == ":"):
        raise UnsafeArchiveError(f"absolute member path {name!r}")
    if ".." in normalized.split("/"):
        raise UnsafeArchiveError(f"member path climbs out of the folder: {name!r}")
    root = dest.resolve()
    target = (root / normalized).resolve()
    if target != root and root not in target.parents:
        raise UnsafeArchiveError(f"member resolves outside the folder: {name!r}")


def _safe_extract(archive: Path, dest_dir: Path) -> None:
    """Extract a .zip or .tar.gz into dest_dir, refusing any unsafe member.

    Every member is checked before anything is written, so a bad archive
    leaves no partial extraction. Tar links, devices and fifos are refused
    outright (MediaMTX ships none), and the stdlib "data" filter is applied
    on top where the running Python has it.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive, "r") as z:
            infos = z.infolist()
            for info in infos:
                _check_member_name(dest_dir, info.filename)
            _check_archive_size(len(infos), sum(i.file_size for i in infos))
            z.extractall(dest_dir)
        return
    with tarfile.open(archive, "r:gz") as t:
        members = t.getmembers()
        for member in members:
            _check_member_name(dest_dir, member.name)
            if not (member.isfile() or member.isdir()):
                raise UnsafeArchiveError(f"link or special file in archive: {member.name!r}")
        _check_archive_size(len(members), sum(m.size for m in members))
        if hasattr(tarfile, "data_filter"):
            t.extractall(dest_dir, filter="data")
        else:
            t.extractall(dest_dir)


class RtspServerManager:
    """Download, start, stop, and monitor a local MediaMTX RTSP server."""

    def __init__(self, tools_dir: Path, extra_search_dirs: list[Path] | None = None):
        # tools_dir is the WRITABLE location downloads land in (under %APPDATA%
        # for an installed app). extra_search_dirs are additional read-only
        # places an existing binary may already live (the frozen bundle, the
        # legacy repo tools/ dir). FIX 5.
        self.tools_dir = tools_dir
        self.extra_search_dirs: list[Path] = list(extra_search_dirs or [])
        self._lock = threading.Lock()

        # subprocess handles
        self._proc: subprocess.Popen | None = None
        self._push_proc: subprocess.Popen | None = None

        # mutable state (all access under _lock)
        self._server_running: bool = False
        self._pushing: bool = False
        self._push_source: str | None = None
        self._push_stream: str | None = None
        self._download_progress: str | None = None  # "0%" … "100%" | "extracting" | "done"
        self._download_error: str | None = None
        self._server_error: str | None = None
        self._downloading: bool = False


    @property
    def _exe_name(self) -> str:
        _, exe = _platform_asset()
        return exe

    @property
    def binary_path(self) -> Path:
        """The download destination (must be writable). Resolution for an
        EXISTING binary is done by resolved_binary(), which checks more places."""
        return self.tools_dir / "mediamtx" / self._exe_name

    def _search_locations(self) -> list[Path]:
        """Candidate mediamtx paths, in priority order (FIX 5).

        Order: the writable tools dir (where we download), then any extra search
        dirs (frozen bundle / legacy repo tools/), then the frozen bundle next to
        the executable, then PATH. The first one that exists wins.
        """
        exe = self._exe_name
        cands: list[Path] = [self.tools_dir / "mediamtx" / exe]
        for d in self.extra_search_dirs:
            cands.append(Path(d) / "mediamtx" / exe)
            cands.append(Path(d) / exe)

        # Frozen bundle: next to the executable and the PyInstaller _MEIPASS root.
        roots: list[Path] = []
        if getattr(sys, "frozen", False):
            roots.append(Path(sys.executable).resolve().parent)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
        for r in roots:
            cands.append(r / "tools" / "mediamtx" / exe)
            cands.append(r / "mediamtx" / exe)
            cands.append(r / exe)

        # System PATH.
        on_path = shutil.which("mediamtx")
        if on_path:
            cands.append(Path(on_path))
        return cands

    def resolved_binary(self) -> Path | None:
        """Return the first existing mediamtx binary across all locations, or None."""
        for p in self._search_locations():
            try:
                if p.is_file():
                    return p
            except OSError:
                continue
        return None

    def binary_present(self) -> bool:
        return self.resolved_binary() is not None


    def start_download(self, progress_cb: Callable[[str], None] | None = None) -> threading.Thread:
        """Start the download in a daemon thread.  Returns the thread."""
        with self._lock:
            if self._downloading:
                raise RuntimeError("Download already in progress")
            self._downloading = True
            self._download_progress = "0%"
            self._download_error = None

        def _worker():
            try:
                self._do_download(progress_cb)
            except Exception as exc:
                with self._lock:
                    self._download_error = str(exc)
                    self._download_progress = None
            finally:
                with self._lock:
                    self._downloading = False

        t = threading.Thread(target=_worker, daemon=True, name="mediamtx-download")
        t.start()
        return t

    def _do_download(self, progress_cb: Callable[[str], None] | None) -> None:
        fname, _exe = _platform_asset()
        url = f"{_GITHUB_BASE}/{fname}"
        dest_dir = self.tools_dir / "mediamtx"
        dest_dir.mkdir(parents=True, exist_ok=True)
        archive = dest_dir / fname
        expected = MEDIAMTX_SHA256.get(fname)
        if expected is None:
            raise DownloadIntegrityError(
                f"No pinned checksum for {fname}; this platform is not supported"
            )

        def _report(pct: int) -> None:
            with self._lock:
                self._download_progress = f"{pct}%"
            if progress_cb:
                progress_cb(f"{pct}%")

        _fetch_verified(url, archive, expected, _report)

        with self._lock:
            self._download_progress = "extracting"
        if progress_cb:
            progress_cb("extracting")

        _safe_extract(archive, dest_dir)

        archive.unlink(missing_ok=True)

        if platform.system() != "Windows":
            self.binary_path.chmod(0o755)

        with self._lock:
            self._download_progress = "done"
        if progress_cb:
            progress_cb("done")


    def start(self) -> None:
        """Start MediaMTX.  Raises RuntimeError if not ready, already running,
        or if the server exits instead of listening."""
        with self._lock:
            if self._server_running:
                raise RuntimeError("RTSP server is already running")
            if self._downloading:
                # The exe is on disk before unpacking ends; Windows refuses to run it then.
                raise RuntimeError("MediaMTX is still downloading. Try again in a moment.")
        binary = self.resolved_binary()
        if binary is None:
            raise RuntimeError("MediaMTX binary not found. Run download first.")

        config = binary.parent / "svcs-mediamtx.yml"
        config.write_text(_LOOPBACK_CONFIG, encoding="utf-8")
        if _port_open():
            raise RuntimeError(f"Port {RTSP_PORT} is already in use by another program")
        log_path = binary.parent / "svcs-mediamtx.log"
        with open(log_path, "wb") as out:
            proc = subprocess.Popen(
                [str(binary), str(config)],
                stdout=out,
                stderr=subprocess.STDOUT,
                cwd=str(binary.parent),
            )
        if not _wait_until_listening(proc):
            detail = _last_log_line(log_path)
            message = "The RTSP server exited right after starting" + (f": {detail}" if detail else "")
            with self._lock:
                self._server_error = message
            raise RuntimeError(message)
        with self._lock:
            self._proc = proc
            self._server_running = True
            self._server_error = None

    def stop(self) -> None:
        """Stop MediaMTX and any active FFmpeg push."""
        self.stop_push()
        with self._lock:
            proc = self._proc
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        with self._lock:
            self._proc = None
            self._server_running = False

    def is_running(self) -> bool:
        """Return True if the server process is alive."""
        with self._lock:
            proc = self._proc
            running = self._server_running
        if running and proc and proc.poll() is not None:
            # Died unexpectedly
            with self._lock:
                self._server_running = False
                self._server_error = "MediaMTX exited unexpectedly"
            return False
        return running


    def push(self, video_path: str, stream_name: str = DEFAULT_STREAM) -> None:
        """Loop video_path into the RTSP server via FFmpeg.

        The video is re-read from the start each loop (-stream_loop -1) at
        real-time pace (-re) so it acts like a live camera feed.
        Audio is dropped because surveillance pipelines don't use it.
        """
        self.stop_push()

        rtsp_dest = f"rtsp://{RTSP_HOST}:{RTSP_PORT}/{stream_name}"
        cmd = [
            ffmpeg_path(), "-y",
            "-re",               # real-time pacing (simulate live camera)
            "-stream_loop", "-1",  # loop indefinitely
            *LOCAL_INPUT_PROTOCOLS, "-i", video_path,
            "-vcodec", "copy",   # passthrough (no re-encode needed)
            "-an",               # drop audio
            "-f", "rtsp",
            rtsp_dest,
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        with self._lock:
            self._push_proc = proc
            self._pushing = True
            self._push_source = video_path
            self._push_stream = stream_name

    def stop_push(self) -> None:
        """Stop the active FFmpeg push process."""
        with self._lock:
            proc = self._push_proc
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        with self._lock:
            self._push_proc = None
            self._pushing = False
            self._push_source = None
            self._push_stream = None


    def get_state(self) -> dict:
        """Return a JSON-serialisable snapshot of current manager state."""
        running = self.is_running()  # also detects unexpected exits

        with self._lock:
            pushing = self._pushing
            push_source = self._push_source
            push_stream = self._push_stream
            # Detect push process that exited on its own
            pp = self._push_proc
            if pushing and pp and pp.poll() is not None:
                self._pushing = False
                self._push_source = None
                self._push_stream = None
                pushing = False
                push_source = None
                push_stream = None

        return {
            "binary_present": self.binary_present(),
            "version": MEDIAMTX_VERSION,
            "server_running": running,
            "pushing": pushing,
            "push_source": push_source,
            "push_stream": push_stream,
            "rtsp_url": (
                f"rtsp://{RTSP_HOST}:{RTSP_PORT}/{push_stream or DEFAULT_STREAM}"
                if running else None
            ),
            "downloading": self._downloading,
            "download_progress": self._download_progress,
            "download_error": self._download_error,
            "server_error": self._server_error,
        }
