"""Moving library videos into the trash folder and finding them again.

One reason to change: trash behaviour.
"""

import os
import time
from pathlib import Path

from surveillance.server.logging_setup import log
from surveillance.server.services.library_paths import TRASH_DIRNAME, _safe_video
from surveillance.server.services.library_listing import _WalkBudget


def _unique_trash_target(trash: Path, name: str) -> Path:
    """A name inside ``trash`` that does not exist yet (adds a timestamp)."""
    target = trash / name
    if not target.exists():
        return target
    stem, suffix = Path(name).stem, Path(name).suffix
    stamp = time.strftime("%Y%m%d-%H%M%S")
    n = 0
    while True:
        tag = stamp if n == 0 else f"{stamp}-{n}"
        cand = trash / f"{stem}.{tag}{suffix}"
        if not cand.exists():
            return cand
        n += 1


def _move_one_to_trash(raw, folder: str, moved: list, failed: list) -> None:
    """Move one requested path into its trash folder, noting the outcome."""
    p = _safe_video(raw if isinstance(raw, str) else "", folder, destructive=True)
    if p is None:
        failed.append({"path": raw if isinstance(raw, str) else "",
                       "error": "not a video file"})
        return
    trash = p.parent / TRASH_DIRNAME
    try:
        trash.mkdir(exist_ok=True)
        target = _unique_trash_target(trash, p.name)
        p.replace(target)
    except OSError as exc:
        log.warning("Library: could not move %s to trash: %s", p.name, exc)
        failed.append({"path": str(p), "error": "could not move the file"})
        return
    log.info("Library: moved %s to %s", p.name, trash)
    moved.append({"path": str(p), "trash": str(target)})


def _safe_trashed(raw, context_folder: str = ""):
    """Like _safe_video, but the file must sit directly inside a trash folder."""
    p = _safe_video(raw if isinstance(raw, str) else "", context_folder, destructive=True)
    if p is None or p.parent.name != TRASH_DIRNAME:
        return None
    return p

_TRASH_MAX_DEPTH = 4


def _find_trash_dirs(folder: Path):
    """Every ``.svcs_trash`` folder at or below ``folder`` (hls folders skipped).

    Same depth limit as the encrypted clip list, plus the listing's folder
    and time budget, so a broad folder cannot walk the whole disk.
    """
    found = []
    budget = _WalkBudget()
    base_depth = len(folder.parts)
    for dirpath, dirnames, _files in os.walk(folder):
        if not budget.spend():
            break
        if TRASH_DIRNAME in dirnames:
            found.append(Path(dirpath) / TRASH_DIRNAME)
        if len(Path(dirpath).parts) - base_depth >= _TRASH_MAX_DEPTH:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames
                       if d.lower() not in ("hls", TRASH_DIRNAME) and not d.startswith(".")]
    return found


def _drop_if_empty(trash: Path) -> None:
    try:
        trash.rmdir()  # only succeeds when nothing is left inside
    except OSError:
        pass
