"""
Library / gallery routes (FIX 6).

Browse compressed (or any) videos in-app as a gallery, then send one into the
compress flow. Endpoints:

  * GET  /api/library/videos   - list videos in a folder (paginated)
  * GET  /api/library/meta     - ffprobe metadata for one video
  * GET  /api/library/thumb    - a cached JPEG thumbnail (generated lazily)
  * GET  /api/library/file     - stream the video file (range-enabled) for the
                                 inline detail player
  * POST /api/library/compress - validate a path and hand it to the start flow
  * POST /api/library/delete   - move videos to a recoverable .svcs_trash folder
  * GET  /api/library/trash    - list what is in the trash
  * POST /api/library/trash/restore - put trashed videos back
  * POST /api/library/trash/purge   - erase trashed videos for good (confirm: true)

Thumbnails are generated with one ffmpeg frame and cached under the OS cache dir
so listing stays fast and the request thread is never blocked twice for the same
clip. Folder defaults to the user's chosen output directory.

Author: Bloodawn (KheivenD), 2026-06-03 (FIX 6 - library/gallery).
"""

import os
import subprocess
from pathlib import Path

from flask import Blueprint, jsonify, request, send_file

from surveillance.server.logging_setup import log
from surveillance.server.services import blurhash as _bh
from surveillance.server.services.idempotency import idempotent
from surveillance.media.ffmpeg import ffprobe_path, LOCAL_INPUT_PROTOCOLS
from surveillance.storage import compressed_index as _cidx
from surveillance.storage import box_track
from surveillance.server.security import path_safety as _ps
from surveillance.server.security.auth import is_loopback_addr, password_only, refuse_device_token

library_bp = Blueprint("library", __name__)

# The universal ingest set, so vendor/DVR exports show in the Library. A vendor
# original will not play in a browser <video> tag, but its mp4 output does.
from surveillance.server.services.library_paths import (  # noqa: F401 (re-exported)
    VIDEO_EXTS,
    TRASH_DIRNAME,
    _resolve_folder,
    _is_fs_root,
    _safe_video,
    _resolve_video_file,
    _inside_context,
    _safe_enc,
)
from surveillance.server.services.library_listing import (  # noqa: F401 (re-exported)
    _LIB_CACHE_TTL_S,
    _LIB_CACHE_MAX_FOLDERS,
    _LIB_CACHE_CAP,
    _lib_cache_lock,
    _lib_key_locks,
    _LIB_MAX_DIRS,
    _LIB_MAX_WALK_S,
    _WalkBudget,
    _lib_cache,
    _reset_library_cache,
    _suffix,
    _iter_video_entries,
    _classify_items,
    _walk_and_classify,
    _cached_listing,
    _parse_ext_filter,
    _DIGITS,
    _natural_key,
    _name_matches,
    _filter_library_items,
    _sort_library_items,
    _filter_by_label_and_mode,
)
from surveillance.server.services.library_thumbnails import (  # noqa: F401 (re-exported)
    _attach_blurhash,
    _thumb_path,
    _THUMB_SLOTS,
    _make_thumb,
)
from surveillance.server.services.library_trash import (  # noqa: F401 (re-exported)
    _unique_trash_target,
    _move_one_to_trash,
    _safe_trashed,
    _TRASH_MAX_DEPTH,
    _find_trash_dirs,
    _drop_if_empty,
)

_MAX_DELETE_BATCH = 200

_MIME = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime",
    ".mkv": "video/x-matroska", ".webm": "video/webm", ".avi": "video/x-msvideo",
    ".ts": "video/mp2t", ".mpg": "video/mpeg", ".mpeg": "video/mpeg",
    ".wmv": "video/x-ms-wmv", ".flv": "video/x-flv",
}


def _int_arg(name: str, default=None):
    raw = (request.args.get(name, "") or "").strip()
    if not raw:
        return default
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return default


@library_bp.route("/api/library/folder", methods=["POST"])
def api_library_set_folder():
    """Remember the folder the Library reopens in.

    This is a POST, not a side effect of listing, because the remembered
    folder becomes a media root for every client: a GET must not change it,
    and a GET is outside the CSRF guard (cleanup review S08-011). A device
    token cannot move it and a filesystem root or the home folder is refused.
    """
    refusal = refuse_device_token("only the dashboard can change the library folder")
    if refusal is not None:
        return refusal
    data = request.get_json(silent=True)
    raw = data.get("folder") if isinstance(data, dict) else None
    if not isinstance(raw, str) or not raw.strip():
        return jsonify({"error": "folder is required"}), 400
    try:
        folder = Path(raw.strip()).resolve()
    except (OSError, ValueError):
        return jsonify({"error": "folder is not valid"}), 400
    if not folder.is_dir():
        return jsonify({"error": "folder not found"}), 404
    if _ps.is_too_broad_root(folder):
        return jsonify({"error": "pick a media folder, not a drive or home folder"}), 400
    from surveillance.server.services.gui_state_persist import set_library_folder
    set_library_folder(str(folder))
    return jsonify({"ok": True, "folder": str(folder)})


def _lower_arg(name: str, default: str = "") -> str:
    """A query parameter, stripped and lower-cased; empty falls back to default."""
    return (request.args.get(name, default) or default).strip().lower()


@library_bp.route("/api/library/videos", methods=["GET"])
def api_library_videos():
    """List videos in a folder, with search / filters / sort, paginated.

    Query params (all optional):
      folder      - directory to list (defaults to the chosen output folder)
      q           - case-insensitive filename substring filter (R2.3 search)
      ext         - comma-separated extensions to keep (e.g. "mp4,mkv")
      min_size    - minimum size in BYTES
      max_size    - maximum size in BYTES
      label       - keep clips whose detected labels include this one (person, vehicle ...)
      mode        - keep clips made by this mode (mode0 .. mode3)
      sort        - name | size | date   (default: date)
      order       - asc | desc           (default: desc)
      page, page_size

    Thumbnails are NOT generated here (the grid loads them lazily). The chosen
    folder is remembered so the Library reopens where the user left off.
    """
    folder = _resolve_folder(request.args.get("folder", ""))
    q = _lower_arg("q")
    allowed_exts = _parse_ext_filter(_lower_arg("ext"))
    min_size = _int_arg("min_size")
    max_size = _int_arg("max_size")
    sort = _lower_arg("sort", "date")
    order = _lower_arg("order", "desc")
    kind = _lower_arg("kind", "all")
    if kind not in ("all", "original", "compressed"):
        kind = "all"
    page = max(1, _int_arg("page", 1))
    page_size = min(200, max(1, _int_arg("page_size", 60)))

    if not folder.is_dir():
        return jsonify({"folder": str(folder), "exists": False,
                        "total": 0, "videos": []})

    # Recurse by default so a parent folder finds nested clips (the walk is
    # capped). ``recursive=0`` lists the top level only.
    recursive = _lower_arg("recursive", "1") not in ("0", "false", "no")
    # refresh=1 forces a rebuild past the cache TTL.
    force = _lower_arg("refresh") in ("1", "true", "yes")

    listing = _cached_listing(folder, recursive, force=force)
    all_items = listing["items"]
    exts = listing["exts"]
    truncated = listing["truncated"]
    if listing.get("error"):
        return jsonify({"folder": str(folder), "exists": True,
                        "error": listing["error"], "total": 0, "videos": []}), 200

    items = _filter_library_items(all_items, allowed_exts, q, min_size, max_size, kind)
    _sort_library_items(items, sort, order)

    # Detected labels (person, vehicle ...) and the mode that made each clip.
    # label / mode are optional filters; without them only the page shown is
    # looked up.
    label_f = _lower_arg("label")
    mode_f = _lower_arg("mode")
    from surveillance.server.services import library_labels as _ll
    if label_f or mode_f:
        items = _filter_by_label_and_mode(_ll.attach(items), label_f, mode_f)

    total = len(items)
    start = (page - 1) * page_size
    page_items = items[start:start + page_size]
    if not (label_f or mode_f):
        page_items = _ll.attach(page_items)
    # "From <phone>" for clips a paired phone uploaded (and their compressed copies).
    from surveillance.server.services import upload_sources as _us
    page_items = _us.attach(page_items)
    page_items = _attach_blurhash(page_items)
    return jsonify({
        "folder": str(folder), "exists": True, "total": total,
        "page": page, "page_size": page_size,
        "sort": sort, "order": order, "extensions": exts, "kind": kind,
        "recursive": recursive, "truncated": truncated,
        "videos": page_items,
    })


def _scan_dir_entries(base: Path):
    """(subdirectories, count of video files) directly inside ``base``."""
    dirs = []
    video_count = 0
    # scandir answers is_dir()/is_file() without a stat per entry.
    with os.scandir(base) as it:
        entries = sorted(it, key=lambda e: e.name.lower())
    for entry in entries:
        try:
            if entry.is_dir():
                dirs.append({"name": entry.name, "path": entry.path})
            elif entry.is_file() and _suffix(entry.name) in VIDEO_EXTS:
                video_count += 1
        except OSError:
            continue
    return dirs, video_count


@library_bp.route("/api/library/list_dirs", methods=["GET"])
def api_library_list_dirs():
    """List subdirectories for the in-app folder browser (R2.3 follow-up).

    A native dialog cannot run from the frozen app (sys.executable is the
    bundled exe) or for a remote browser. This returns the immediate
    subdirectories of ``path`` plus the parent so the UI can walk the tree.
    With no path it returns the drive roots (Windows) or "/".

    Returns: {"path": str, "parent": str|null, "is_root": bool,
              "dirs": [{"name": str, "path": str}],
              "video_count": int}   # videos directly in this folder
    """
    raw = (request.args.get("path", "") or "").strip()

    # No path -> top level: drive letters on Windows, "/" elsewhere.
    if not raw:
        if os.name == "nt":
            from surveillance.server.services.cloud_detection import _windows_drive_roots
            roots = _windows_drive_roots()
            dirs = [{"name": str(r), "path": str(r)} for r in roots]
            return jsonify({"path": "", "parent": None, "is_root": True,
                            "dirs": dirs, "video_count": 0})
        raw = "/"

    try:
        base = Path(raw).resolve()
    except (OSError, ValueError):
        return jsonify({"error": "invalid path"}), 400
    if not base.is_dir():
        return jsonify({"error": "not a directory", "path": str(base)}), 400

    try:
        dirs, video_count = _scan_dir_entries(base)
    except OSError as exc:
        log.warning("Folder listing failed for %s: %s", base, exc)
        return jsonify({"error": "could not read folder", "path": str(base)}), 200

    parent = str(base.parent) if base.parent != base else None
    # On Windows a drive root's parent is itself; expose "" so the UI can go to
    # the drive list.
    if os.name == "nt" and base.parent == base:
        parent = ""
    return jsonify({"path": str(base), "parent": parent, "is_root": False,
                    "dirs": dirs, "video_count": video_count})


@library_bp.route("/api/library/browse_folder", methods=["GET"])
def api_library_browse_folder():
    """Open a NATIVE folder picker on the host and return the chosen directory.

    Windows uses a PowerShell ``FolderBrowserDialog`` because the frozen app's
    ``sys.executable`` cannot run ``python -c``; other platforms use tkinter.
    The dialog runs in a separate process so it never blocks the Flask worker.
    Returns {"path": "..."} (empty if cancelled), or {"path": "", "error":
    "not_local" | "no_dialog"} when no dialog could be shown, so the page
    opens its in-app folder browser instead of treating it as a cancel.
    """
    from surveillance.server.native_dialog import pick_folder_strict, DialogUnavailable
    # The dialog opens on the host's screen, which a phone or another PC on
    # the LAN cannot see.
    if not is_loopback_addr(request.remote_addr):
        return jsonify({"path": "", "error": "not_local"})
    try:
        return jsonify({"path": pick_folder_strict("Select a folder of videos")})
    except DialogUnavailable as exc:
        log.warning("Native folder picker unavailable: %s", exc)
        return jsonify({"path": "", "error": "no_dialog"})


@library_bp.route("/api/library/meta", methods=["GET"])
def api_library_meta():
    """Return ffprobe metadata (duration, dims, fps, codec) for one video."""
    p = _safe_video(request.args.get("path", ""), request.args.get("folder", ""))
    if p is None:
        return jsonify({"error": "not a video file"}), 400
    meta = {"name": p.name, "path": str(p), "size": p.stat().st_size}
    try:
        out = subprocess.run(
            [ffprobe_path(), *LOCAL_INPUT_PROTOCOLS, "-v", "error",
             "-select_streams", "v:0",
             "-show_entries", "stream=width,height,r_frame_rate,codec_name:format=duration",
             "-of", "default=noprint_wrappers=1:nokey=0", str(p)],
            capture_output=True, text=True, timeout=20,
        )
        for line in out.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                meta[k.strip()] = v.strip()
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - env dependent
        pass
    return jsonify(meta)


@library_bp.route("/api/library/thumb", methods=["GET"])
def api_library_thumb():
    """Return a cached JPEG thumbnail, generating it once with ffmpeg if needed."""
    p = _safe_video(request.args.get("path", ""), request.args.get("folder", ""))
    if p is None:
        return jsonify({"error": "not a video file"}), 400
    thumb = _thumb_path(p)
    if not thumb.exists() and not _make_thumb(p, thumb):
        return jsonify({"error": "could not generate thumbnail"}), 404
    if not _bh.sidecar(thumb).exists():
        _bh.write_for(thumb)  # thumbnails cached before placeholders existed
    return send_file(str(thumb), mimetype="image/jpeg", conditional=True)


@library_bp.route("/api/library/boxes", methods=["GET"])
def api_library_boxes():
    """The boxes kept beside a clip, for the player to draw. 204 when none."""
    p = _safe_video(request.args.get("path", ""), request.args.get("folder", ""))
    if p is None:
        return jsonify({"error": "not a video file"}), 400
    track = box_track.sidecar_path(p)
    if not track.is_file() or track.is_symlink():
        return "", 204
    resp = send_file(str(track), mimetype="text/plain", conditional=False, max_age=0)
    resp.headers["Content-Encoding"] = "gzip"
    return resp


@library_bp.route("/api/library/file", methods=["GET"])
def api_library_file():
    """Stream a video file (range-enabled) for the inline detail player."""
    p = _safe_video(request.args.get("path", ""), request.args.get("folder", ""))
    if p is None:
        return jsonify({"error": "not a video file"}), 400
    mime = _MIME.get(p.suffix.lower(), "application/octet-stream")
    return send_file(str(p), mimetype=mime, conditional=True)


@library_bp.route("/api/library/encrypted", methods=["GET"])
def api_library_encrypted():
    """List .enc clips under the library folder (newest first, max 500).

    The phone decrypts them itself, so the password never reaches the server.
    """
    folder = _resolve_folder(request.args.get("folder", ""))
    if not folder.is_dir():
        return jsonify({"items": [], "count": 0})
    # Only the operator's media folders. Unlike the video grid this route
    # walks subfolders, so it must not be pointed at C:\\ or a home folder.
    if not _ps.is_path_allowed(folder, _ps.allowed_media_roots()):
        return jsonify({"error": "folder is outside the media folders"}), 400
    items = []
    visited = 0
    base_depth = len(folder.parts)
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d != ".svcs_trash"]
        if len(Path(root).parts) - base_depth >= 4:
            dirs[:] = []
        for name in files:
            visited += 1
            if visited > 20000:
                break
            if not name.lower().endswith(".enc"):
                continue
            fp = Path(root) / name
            try:
                st = fp.stat()
            except OSError:
                continue
            items.append({"name": name, "path": str(fp), "size": st.st_size,
                          "mtime": st.st_mtime})
        if visited > 20000:
            break
    items.sort(key=lambda i: i["mtime"], reverse=True)
    items = items[:500]
    return jsonify({"items": items, "count": len(items), "folder": str(folder)})


@library_bp.route("/api/library/enc_file", methods=["GET"])
def api_library_enc_file():
    """Download one encrypted clip as raw bytes (range-enabled)."""
    p = _safe_enc(request.args.get("path", ""), request.args.get("folder", ""))
    if p is None:
        return jsonify({"error": "not an encrypted clip"}), 400
    return send_file(str(p), mimetype="application/octet-stream", conditional=True)


@library_bp.route("/api/library/compress", methods=["POST"])
def api_library_compress():
    """Validate a chosen library video and hand its path back to the UI.

    The front-end then drops the path into the source field and routes it through
    the existing start/upload flow.
    """
    data = request.get_json(silent=True)
    if not data or not isinstance(data, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400
    p = _safe_video(data.get("path", ""), str(data.get("folder", "") or ""))
    if p is None:
        return jsonify({"error": "not a video file"}), 400
    log.info("Library: selected %s for compression", p.name)
    return jsonify({"ok": True, "path": str(p), "name": p.name})


_password_only = password_only(
    message="Deleting videos needs the dashboard password, not a device token.")


@library_bp.route("/api/library/delete", methods=["POST"])
@_password_only
@idempotent
def api_library_delete():
    """Move library videos into a ``.svcs_trash`` folder beside each file.

    Body: ``{"paths": [...], "folder": "<library folder, optional>"}``. Every
    path goes through the same confinement check as the file and compress
    routes. Nothing is erased: the file is renamed into the trash folder, and
    the Library listing skips that folder. The compressed index entry for a
    moved output is dropped so a source can be compressed again.
    """
    data = request.get_json(silent=True)
    if not data or not isinstance(data, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400
    paths = data.get("paths")
    if not isinstance(paths, list) or not paths:
        return jsonify({"error": "paths must be a non-empty list"}), 400
    if len(paths) > _MAX_DELETE_BATCH:
        return jsonify({"error": f"at most {_MAX_DELETE_BATCH} videos per request"}), 400
    folder = str(data.get("folder", "") or "")

    moved, failed = [], []
    for raw in paths:
        _move_one_to_trash(raw, folder, moved, failed)

    if moved:
        _reset_library_cache()
        try:
            _cidx.prune_missing()
        except Exception as exc:  # noqa: BLE001 - index upkeep must not fail the request
            log.debug("Library: index prune after delete failed: %s", exc)
    status = 200 if moved or not failed else 400
    return jsonify({"ok": bool(moved) and not failed, "moved": moved,
                    "failed": failed}), status


# Trash: list, restore, purge (roadmap 12.4)
# Delete (above) only ever MOVES a video into a ``.svcs_trash`` folder beside
# it. These routes finish the story: see what is in the trash, put a video back
# where it came from, or erase it for good. Erasing is the one irreversible
# thing the Library can do, so it needs an explicit ``confirm: true``.

_TRASH_LIST_CAP = 2000


@library_bp.route("/api/library/trash", methods=["GET"])
def api_library_trash():
    """List trashed videos under the library folder, newest first."""
    folder = _resolve_folder(request.args.get("folder", ""))
    if not folder.is_dir():
        return jsonify({"error": "folder not found"}), 404
    items, truncated = [], False
    for trash in _find_trash_dirs(folder):
        try:
            entries = list(os.scandir(trash))
        except OSError:
            continue
        for e in entries:
            try:
                if not e.is_file() or _suffix(e.name) not in VIDEO_EXTS:
                    continue
                st = e.stat()
            except OSError:
                continue
            items.append({"name": e.name, "path": str(Path(e.path).resolve()),
                          "size": st.st_size, "trashed_at": st.st_mtime,
                          "restores_to": str(trash.parent)})
            if len(items) >= _TRASH_LIST_CAP:
                truncated = True
                break
        if truncated:
            break
    items.sort(key=lambda i: i["trashed_at"], reverse=True)
    return jsonify({"items": items, "count": len(items),
                    "total_bytes": sum(i["size"] for i in items),
                    "truncated": truncated})


def _trash_batch(data):
    """Validate a restore/purge body; return (paths, folder, error_response)."""
    if not data or not isinstance(data, dict):
        return None, "", (jsonify({"error": "Request body must be a JSON object"}), 400)
    paths = data.get("paths")
    if not isinstance(paths, list) or not paths:
        return None, "", (jsonify({"error": "paths must be a non-empty list"}), 400)
    if len(paths) > _MAX_DELETE_BATCH:
        return None, "", (jsonify({"error": f"at most {_MAX_DELETE_BATCH} videos per request"}), 400)
    return paths, str(data.get("folder", "") or ""), None


@library_bp.route("/api/library/trash/restore", methods=["POST"])
@_password_only
@idempotent
def api_library_trash_restore():
    """Move trashed videos back next to where they were. Never overwrites."""
    paths, folder, err = _trash_batch(request.get_json(silent=True))
    if err:
        return err
    restored, failed = [], []
    for raw in paths:
        p = _safe_trashed(raw, folder)
        if p is None:
            failed.append({"path": raw if isinstance(raw, str) else "",
                           "error": "not a trashed video"})
            continue
        home = p.parent.parent
        try:
            target = _unique_trash_target(home, p.name)  # a free name in ``home``
            p.replace(target)
        except OSError as exc:
            log.warning("Library: could not restore %s: %s", p.name, exc)
            failed.append({"path": str(p), "error": "could not move the file back"})
            continue
        _drop_if_empty(p.parent)
        log.info("Library: restored %s to %s", p.name, home)
        restored.append({"path": str(p), "restored": str(target)})
    if restored:
        _reset_library_cache()
    status = 200 if restored or not failed else 400
    return jsonify({"ok": bool(restored) and not failed, "restored": restored,
                    "failed": failed}), status


@library_bp.route("/api/library/trash/purge", methods=["POST"])
@_password_only
def api_library_trash_purge():
    """Erase trashed videos for good. Needs ``"confirm": true`` in the body."""
    data = request.get_json(silent=True)
    paths, folder, err = _trash_batch(data)
    if err:
        return err
    if data.get("confirm") is not True:
        return jsonify({"error": "purging is permanent; send confirm: true"}), 400
    purged, failed, freed = [], [], 0
    for raw in paths:
        p = _safe_trashed(raw, folder)
        if p is None:
            failed.append({"path": raw if isinstance(raw, str) else "",
                           "error": "not a trashed video"})
            continue
        try:
            size = p.stat().st_size
            p.unlink()
        except OSError as exc:
            log.warning("Library: could not purge %s: %s", p.name, exc)
            failed.append({"path": str(p), "error": "could not delete the file"})
            continue
        # Only when no newer clip has taken the name outside the trash.
        if not (p.parent.parent / p.name).exists():
            box_track.remove(p.parent.parent / p.name)
        _drop_if_empty(p.parent)
        freed += size
        log.info("Library: purged %s from the trash", p.name)
        purged.append({"path": str(p)})
    if purged:
        _reset_library_cache()
    status = 200 if purged or not failed else 400
    return jsonify({"ok": bool(purged) and not failed, "purged": purged,
                    "failed": failed, "freed_bytes": freed}), status
