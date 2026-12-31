"""
The Dev tab: what the terminal shows, and where the log files are.

Password or local use only. A paired phone's token cannot read developer output.

Author: Bloodawn (KheivenD), 2026-12-30.
"""

import subprocess
import sys
from pathlib import Path

from flask import Blueprint, jsonify, request

from surveillance.server.logging_setup import _LOG_FILE, log
from surveillance.server.security.auth import password_only
from surveillance.server.terminal_capture import log_path

dev_bp = Blueprint("dev", __name__)

_FIRST_READ = 64 * 1024    # how far back a new viewer starts
_MAX_BEHIND = 256 * 1024   # a viewer further behind than this jumps to the end


def _sources() -> dict[str, Path]:
    return {"terminal": log_path(), "detailed": Path(_LOG_FILE)}


def read_tail(path: Path, after: int | None) -> dict:
    """Whole lines of ``path`` from byte offset ``after``.

    ``reset`` tells the viewer to replace what it has instead of adding to it.
    """
    try:
        size = path.stat().st_size
    except OSError:
        return {"text": "", "next": 0, "reset": True}
    reset = after is None or after < 0 or after > size or size - after > _MAX_BEHIND
    start = max(0, size - _FIRST_READ) if reset else after
    try:
        with open(path, "rb") as handle:
            if start:
                # One byte early shows whether start is already a line start.
                handle.seek(start - 1)
                data = handle.read(size - start + 1)
                before, data = data[:1], data[1:]
            else:
                before, data = b"\n", handle.read(size)
    except OSError:
        return {"text": "", "next": 0, "reset": True}
    if reset and before != b"\n":
        cut = data.find(b"\n") + 1
        data, start = data[cut:], start + cut
    end = data.rfind(b"\n") + 1  # a half written line waits for the next poll
    text = data[:end].decode("utf-8", errors="replace").replace("\r\n", "\n")
    return {"text": text,
            "next": start + end, "reset": reset}


@dev_bp.route("/api/dev/output")
@password_only
def api_dev_output():
    source = request.args.get("source", "terminal")
    sources = _sources()
    if source not in sources:
        return jsonify({"error": "Unknown log"}), 400
    reply = read_tail(sources[source], request.args.get("after", type=int))
    reply["paths"] = {name: str(path) for name, path in sources.items()}
    return jsonify(reply)


@dev_bp.route("/api/dev/open_logs", methods=["POST"])
@password_only
def api_dev_open_logs():
    """Open the log folder on the computer running SVCS. Takes no path."""
    folder = log_path().parent
    folder.mkdir(parents=True, exist_ok=True)
    opener = {"win32": "explorer", "darwin": "open"}.get(sys.platform, "xdg-open")
    try:
        subprocess.Popen([opener, str(folder)])
    except OSError as exc:
        log.warning("Could not open the log folder %s: %s", folder, exc)
        return jsonify({"error": "Could not open the folder"}), 500
    return jsonify({"ok": True, "path": str(folder)})
