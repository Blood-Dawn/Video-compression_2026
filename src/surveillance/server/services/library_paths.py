"""Which library paths a request may touch.

One reason to change: the access rules.
"""

from pathlib import Path

from surveillance.server.services.cloud_detection import _default_output_dir
from surveillance.server.security import path_safety as _ps
from surveillance.media.video_formats import ALL_INGEST_EXTS as _ALL_INGEST_EXTS


VIDEO_EXTS = set(_ALL_INGEST_EXTS)

# Videos removed from the Library are moved here (beside the file), never
# erased, so a wrong click can be undone by moving the file back.
TRASH_DIRNAME = ".svcs_trash"


def _resolve_folder(raw: str) -> Path:
    """Resolve the requested library folder.

    Order: the explicitly requested folder, then the one the user last browsed
    (so the Library reopens where the user left off; the phone sends no folder
    at all and depends on this), then the output dir.
    """
    raw = (raw or "").strip()
    if raw:
        return Path(raw).resolve()
    from surveillance.server.services.gui_state_persist import get_library_folder
    remembered = (get_library_folder() or "").strip()
    if remembered:
        p = Path(remembered)
        # The folder may be unmounted or renamed; fall back instead of
        # showing an empty library.
        if p.is_dir():
            return p
    return Path(_default_output_dir())


def _is_fs_root(p: Path) -> bool:
    """True for "/" or a drive root such as "C:\\": never a library folder."""
    return p.parent == p


def _safe_video(raw: str, context_folder: str = "", destructive: bool = False):
    """Resolve a video path; return Path if it is an existing video file, else None.

    ``context_folder`` is the folder the client is browsing. Clients share the
    server-global "last library folder" that allowed_media_roots() derives
    from, so when the desktop browses elsewhere a phone's listed paths would
    fall out of the allowed set mid-session, so reads honor it. The path must
    still be a real video file strictly inside that folder, and a filesystem
    root is never accepted as one.

    ``destructive`` (delete, restore, purge) ignores the context folder: a
    client-named folder must not decide which files can be moved or erased
    (cleanup review S08-010), and a root such as "/" never counts.
    """
    p = _resolve_video_file(raw)
    if p is None:
        return None
    roots = [r for r in _ps.allowed_media_roots() if not _is_fs_root(Path(r))]
    if _ps.is_path_allowed(p, roots):
        return p
    if destructive:
        return None
    return p if _inside_context(p, context_folder) else None


def _resolve_video_file(raw: str):
    """Resolve ``raw`` to an existing video file, or None."""
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        p = Path(raw).resolve()
    except (OSError, ValueError):
        return None
    # Must be an existing video file AND confined to one of the operator's media
    # folders (SEC-003); without the confinement /api/library/file could stream
    # any video on the host.
    try:
        is_video = p.is_file() and p.suffix.lower() in VIDEO_EXTS
    except OSError:  # name too long and similar: not a video, not a 500
        return None
    return p if is_video else None


def _inside_context(p: Path, context_folder: str) -> bool:
    """True when ``p`` is strictly inside the browsed folder, which is a real
    directory and not a filesystem root."""
    ctx = (context_folder or "").strip()
    if not ctx:
        return False
    try:
        root = Path(ctx).resolve()
        if not root.is_dir() or _is_fs_root(root):
            return False
        p.relative_to(root)  # ValueError if p is not inside root
        return True
    except (OSError, ValueError):
        return False


def _safe_enc(raw: str, context_folder: str = ""):
    """Resolve a path to an existing ``.enc`` file inside an allowed folder.

    Same confinement rules as ``_safe_video``. The bytes are ciphertext, so
    serving them leaks nothing the files themselves would not, but the route
    still must not read arbitrary files off the host.
    """
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        p = Path(raw).resolve()
        if not (p.is_file() and p.suffix.lower() == ".enc"):
            return None
    except (OSError, ValueError):
        return None
    roots = [r for r in _ps.allowed_media_roots() if not _is_fs_root(Path(r))]
    if _ps.is_path_allowed(p, roots):
        return p
    ctx = (context_folder or "").strip()
    if ctx:
        try:
            root = Path(ctx).resolve()
            if root.is_dir() and not _is_fs_root(root):
                p.relative_to(root)
                return p
        except (OSError, ValueError):
            return None
    return None
