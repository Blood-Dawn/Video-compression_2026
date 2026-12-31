"""The wording of push messages, with file paths removed.

One reason to change: what a message says.
"""

from __future__ import annotations

import ntpath
import re


def _event_message(ev: dict) -> "tuple[str, str, str]":
    """(title, message, tags) for one behavior event."""
    kind = str(ev.get("kind") or "event")
    label = str(ev.get("label") or "").strip() or "object"
    cam = str(ev.get("camera_id") or "").strip()
    gid = str(ev.get("geometry_id") or "").strip()
    where = f" on {cam}" if cam else ""
    if kind == "line_crossing":
        direction = str(ev.get("direction") or "").strip()
        heading = f" heading {direction}" if direction else ""
        at = f" at {gid}" if gid else ""
        return ("SVCS: line crossed",
                f"A {label} crossed{at}{heading}{where}.", "rotating_light")
    if kind == "loitering":
        dwell = ev.get("dwell_s")
        for_s = f" for {int(float(dwell))}s" if dwell is not None else ""
        at = f" in {gid}" if gid else ""
        return ("SVCS: loitering",
                f"A {label} is loitering{at}{for_s}{where}.", "eyes")
    return ("SVCS: " + kind.replace("_", " "),
            f"A {label} raised {kind.replace('_', ' ')}{where}.", "bell")


def _human_bytes(n: int) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TB"

# A Windows drive or UNC path with any depth, or a POSIX path with at least
# two segments (so "and/or" in prose is left alone).
_SEG = r"[^\s\\/:*?\"<>|]"

_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|\\\\)(?:" + _SEG + r"+[\\/])*" + _SEG + r"*"
    r"|/(?:" + _SEG + r"+/)+" + _SEG + r"*")


def strip_paths(text: str) -> str:
    """Replace every file path in text with its last segment."""
    return _PATH_RE.sub(lambda m: ntpath.basename(m.group(0).rstrip("\\/")), text)


def _job_message(entry: dict) -> "tuple[str, str, str]":
    """(title, message, tags) for one finished job."""
    status = str(entry.get("status") or "completed").lower()
    # Labels are often folder paths and errors often quote FFmpeg's paths;
    # only the last segment leaves the machine.
    label = strip_paths(str(entry.get("label") or "").strip()) or "a run"
    elapsed = entry.get("elapsed_s")
    took = f" in {elapsed}s" if elapsed else ""
    if status == "error":
        err = strip_paths(str(entry.get("error") or "").strip())
        detail = f": {err}" if err else ""
        return ("SVCS: compression failed", f"{label} failed{took}{detail}", "x")
    if str(entry.get("kind") or "") == "cap":
        return ("SVCS: storage cap reached", label, "warning")
    if status == "stopped":
        return ("SVCS: compression stopped", f"{label} was stopped{took}.", "warning")
    bin_, bout = int(entry.get("bytes_in") or 0), int(entry.get("bytes_out") or 0)
    saved = ""
    if bin_ > 0 and bout > 0:
        pct = max(0.0, (1.0 - (bout / bin_)) * 100.0)
        saved = f", {_human_bytes(bin_)} to {_human_bytes(bout)}, {pct:.0f} percent saved"
    return ("SVCS: compression finished", f"{label} finished{took}{saved}.",
            "white_check_mark")
