"""
tests/security/test_ffmpeg_input_protocols.py

Cleanup review S17-051 and S03-014:
  * every FFmpeg or ffprobe call on a local file carries
    -protocol_whitelist file,pipe, so a playlist or concat file renamed to a
    video cannot make FFmpeg open network URLs or other protocols
  * OpenCV's FFmpeg gets the same kind of whitelist through its env var
  * ffmpeg-python encodes run the bundled FFmpeg, not whatever is on PATH
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.media import ffmpeg as ff  # noqa: E402

# Inputs that are not files: a pipe we write to and an FFmpeg test source.
_NOT_FILE_INPUTS = ('"-i", "pipe:0"', '"-f", "lavfi", "-i"')
_PREFIX = "*LOCAL_INPUT_PROTOCOLS, "


def _py_sources():
    return [p for p in SRC.rglob("*.py") if "__pycache__" not in p.parts]


def test_every_file_input_carries_the_protocol_whitelist():
    missing = []
    for path in _py_sources():
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if '"-i"' not in line or any(ok in line for ok in _NOT_FILE_INPUTS):
                continue
            for m in re.finditer(r'"-i"', line):
                if not line[:m.start()].endswith(_PREFIX):
                    missing.append(f"{path.relative_to(ROOT)}:{n}")
    assert missing == []


def test_every_ffprobe_call_carries_the_protocol_whitelist():
    missing = []
    for path in _py_sources():
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "ffprobe_path()," in line and "*LOCAL_INPUT_PROTOCOLS" not in line:
                missing.append(f"{path.relative_to(ROOT)}:{n}")
    assert missing == []


def test_ffmpeg_python_encodes_use_the_bundled_binary():
    src = (SRC / "surveillance" / "engine" / "compression" / "roi_encoder.py").read_text(encoding="utf-8")
    assert ".compile()" not in src
    assert ".run(quiet=True)" not in src
    assert src.count(".compile(cmd=ffmpeg_path())") == 2


def test_opencv_gets_a_protocol_whitelist(monkeypatch):
    monkeypatch.delenv(ff._OPENCV_ENV, raising=False)
    ff.restrict_opencv_protocols()
    value = ff.os.environ[ff._OPENCV_ENV]
    assert value.startswith("protocol_whitelist;file,")
    allowed = value.split(";", 1)[1].split(",")
    assert "rtsp" in allowed and "data" not in allowed and "subfile" not in allowed


def test_a_users_own_opencv_options_are_kept(monkeypatch):
    monkeypatch.setenv(ff._OPENCV_ENV, "rtsp_transport;tcp")
    ff.restrict_opencv_protocols()
    value = ff.os.environ[ff._OPENCV_ENV]
    assert value.startswith("rtsp_transport;tcp|protocol_whitelist;")


def test_timelapse_command_is_whitelisted(tmp_path, monkeypatch):
    from surveillance.media import timelapse
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 1, "", "boom")

    monkeypatch.setattr(timelapse.subprocess, "run", fake_run)
    src = tmp_path / "a.mp4"
    src.write_bytes(b"x")
    timelapse.make_timelapse(src, tmp_path / "out.mp4", speed=8)
    cmd = seen["cmd"]
    i = cmd.index("-i")
    assert cmd[i - 2:i] == ["-protocol_whitelist", "file,pipe"]


@pytest.mark.skipif(not ff.ffmpeg_available(), reason="ffmpeg not installed")
def test_a_playlist_pointing_at_the_network_is_refused(tmp_path):
    playlist = tmp_path / "evil.m3u8"
    playlist.write_text("#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n"
                        "http://127.0.0.1:9/seg.ts\n#EXT-X-ENDLIST\n")
    proc = subprocess.run([ff.ffprobe_path(), *ff.LOCAL_INPUT_PROTOCOLS, "-v", "error",
                           "-show_entries", "stream=codec_type", "-of", "csv=p=0",
                           str(playlist)], capture_output=True, text=True, timeout=30)
    assert "video" not in proc.stdout
    assert "not on whitelist 'file,pipe'" in proc.stderr


@pytest.mark.skipif(not ff.ffmpeg_available(), reason="ffmpeg not installed")
def test_a_real_clip_still_probes_with_the_whitelist(tmp_path):
    clip = tmp_path / "ok.mp4"
    subprocess.run([ff.ffmpeg_path(), "-v", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=64x48:rate=5:duration=1", "-c:v", "libx264", str(clip)],
                   check=True, timeout=60)
    proc = subprocess.run([ff.ffprobe_path(), *ff.LOCAL_INPUT_PROTOCOLS, "-v", "error",
                           "-select_streams", "v:0", "-show_entries", "stream=codec_type",
                           "-of", "csv=p=0", str(clip)], capture_output=True, text=True, timeout=30)
    assert proc.stdout.strip() == "video"
