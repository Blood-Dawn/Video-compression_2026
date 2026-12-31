"""Preview pictures and blur placeholders for library videos.

One reason to change: how previews are made.
"""

import hashlib
import os
import subprocess
import threading
from pathlib import Path

from surveillance.server.services import blurhash as _bh
from surveillance.media.ffmpeg import ffmpeg_path, LOCAL_INPUT_PROTOCOLS
from surveillance.storage import paths as _paths


def _attach_blurhash(items: list) -> list:
    """Add the placeholder hash for clips that already have a thumbnail."""
    out = []
    for item in items:
        try:
            h = _bh.read_for(_thumb_path(Path(item["path"])))
        except OSError:
            h = None
        out.append({**item, "blurhash": h} if h else item)
    return out


def _thumb_path(video: Path) -> Path:
    st = video.stat()
    key = hashlib.sha1(
        f"{video}|{int(st.st_mtime)}|{st.st_size}".encode("utf-8"), usedforsecurity=False
    ).hexdigest()
    return _paths.thumbs_dir() / (key + ".jpg")

# The grid asks for one thumbnail per visible clip at once; ffmpeg runs a few at a time.
_THUMB_SLOTS = threading.BoundedSemaphore(3)


def _make_thumb(video: Path, thumb: Path) -> bool:
    """Write ``thumb`` for ``video``. The file only appears once it is complete.

    ffmpeg writes to a temp name that is moved into place on success, so a
    timeout or a second request for the same clip never leaves or serves a
    truncated JPEG.
    """
    tmp = thumb.with_name(f"{thumb.stem}.{os.getpid()}.{threading.get_ident()}.tmp.jpg")
    with _THUMB_SLOTS:
        try:
            for ss in ("1", "0"):  # try 1s in, then the very first frame
                try:
                    r = subprocess.run(
                        [ffmpeg_path(), "-y", "-ss", ss, *LOCAL_INPUT_PROTOCOLS, "-i", str(video),
                         "-frames:v", "1", "-vf", "scale=320:-2", str(tmp)],
                        capture_output=True, timeout=30,
                    )
                except (OSError, subprocess.SubprocessError):
                    break
                if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
                    os.replace(tmp, thumb)
                    _bh.write_for(thumb)
                    return True
            return False
        finally:
            tmp.unlink(missing_ok=True)
