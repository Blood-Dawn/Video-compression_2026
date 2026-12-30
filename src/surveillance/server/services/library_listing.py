"""Reading a library folder: walk, cache, filter and sort.

One reason to change: how videos are found and ordered.
"""

import os
import re
import threading
import time
from pathlib import Path

from surveillance.server.logging_setup import log
from surveillance.storage import compressed_index as _cidx
from surveillance.server.services.library_paths import VIDEO_EXTS, TRASH_DIRNAME


# Listing cache. The walk (directory listing, a stat per file, classification
# against the compressed index) is linear in file count and does not depend on
# the request's filters, so it is cached per (folder, recursive); filter and
# sort run per request.
#
# TTL rather than mtime-watching: a nested tree changes without the root's
# mtime moving. `refresh=1` forces an exact rebuild.
_LIB_CACHE_TTL_S = 10.0

_LIB_CACHE_MAX_FOLDERS = 4      # ~1 MB per cached folder at the 5000 cap

_LIB_CACHE_CAP = 5000           # max files listed per folder

_lib_cache_lock = threading.Lock()   # guards the table only, never held for a walk

_lib_key_locks: dict = {}            # one lock per (folder, recursive) being built

_LIB_MAX_DIRS = 20000                # folders visited per walk

_LIB_MAX_WALK_S = 15.0               # wall time per walk


class _WalkBudget:
    """Caps one folder walk by folders visited and wall time.

    Video files are capped separately, but a tree with few videos and many
    folders (a drive, a NAS share) would otherwise walk without end.
    """

    def __init__(self, max_dirs: int | None = None, max_seconds: float | None = None):
        self.left = _LIB_MAX_DIRS if max_dirs is None else max_dirs
        self.deadline = time.monotonic() + (
            _LIB_MAX_WALK_S if max_seconds is None else max_seconds)
        self.exhausted = False

    def spend(self) -> bool:
        if self.left <= 0 or time.monotonic() > self.deadline:
            self.exhausted = True
            return False
        self.left -= 1
        return True

_lib_cache: dict = {}           # key -> {"at": float, "items": [...], ...}


def _reset_library_cache() -> None:
    """Drop every cached listing. For tests, and for a factory reset."""
    with _lib_cache_lock:
        _lib_cache.clear()
        _lib_key_locks.clear()


def _suffix(name: str) -> str:
    """Lower-cased extension, with the same edge cases as Path.suffix."""
    dot = name.rfind(".")
    return name[dot:].lower() if 0 < dot < len(name) - 1 else ""


def _iter_video_entries(folder: Path, recursive: bool, budget: "_WalkBudget | None" = None):
    """Yield (DirEntry, posix path relative to folder, resolved folder or None).

    A folder's entries come in directory order, then each subfolder depth
    first. os.scandir answers is_file()/is_dir() from the listing itself (no
    extra stat per file on Windows), and each folder is resolved once.

    hls/ subfolders are not entered: the HLS runner writes transient
    playlist*.ts chunks there while a stream runs, and they are not clips to
    offer for compression. Pointing the library AT an hls folder still lists
    it, since only subfolders below the listing root are skipped.
    """
    stack = [(str(folder), "")]
    while stack:
        if budget is not None and not budget.spend():
            return
        dirpath, rel_prefix = stack.pop()
        try:
            with os.scandir(dirpath) as it:
                entries = list(it)
        except PermissionError:
            # rglob skipped unreadable folders silently; iterdir raised.
            if not recursive:
                raise
            continue
        try:
            resolved_dir = str(Path(dirpath).resolve())
        except (OSError, ValueError):
            resolved_dir = None

        subdirs = []
        for entry in entries:
            try:
                if recursive and entry.is_dir() and not entry.is_symlink():
                    if entry.name.lower() not in ("hls", TRASH_DIRNAME):
                        subdirs.append((entry.path, rel_prefix + entry.name + "/"))
                    continue
                if not entry.is_file():
                    continue
            except OSError:
                continue
            if _suffix(entry.name) in VIDEO_EXTS:
                yield entry, rel_prefix + entry.name, resolved_dir
        # Reversed so the first subfolder is popped (walked) first.
        stack.extend(reversed(subdirs))


def _classify_items(items) -> None:
    """Mark each walked item original or compressed, in place."""
    from surveillance.server.services import library_labels as _ll
    # Load the compressed index once. out_to_src maps a recorded output back to
    # its source so a compressed clip can show where it came from.
    _idx = _cidx._load()
    _entries = _idx.get("entries", {})
    out_to_src = {out: e.get("source", "") for e in _entries.values()
                  for out in _cidx.entry_outputs(e)}
    _comp_dirname = _cidx.COMPRESSED_DIRNAME

    for i in items:
        path_str = i["path"]
        rp = i.pop("_resolved")
        if rp is None:
            try:
                rp = str(Path(path_str).resolve())
            except (OSError, ValueError):
                rp = path_str
        in_comp_loc = _comp_dirname in {p.lower() for p in Path(rp).parts}
        # Clips the index no longer names (before 4.2 it kept one output per
        # source) are still SVCS outputs: the encoder's name plus a database row.
        made_here = (bool(_cidx.OUTPUT_NAME_RE.search(path_str))
                     and _ll.recorded_by_pipeline(path_str))
        if in_comp_loc or rp in out_to_src or made_here:
            i["kind"] = "compressed"
            i["source"] = out_to_src.get(rp)
        else:
            entry = _entries.get(_cidx.signature(path_str))
            i["kind"] = "original"
            i["compressed"] = bool(
                entry and entry.get("output") and Path(entry["output"]).is_file())


def _walk_and_classify(folder: Path, recursive: bool) -> dict:
    """Walk one folder and classify every video in it. The expensive half.

    Returns the shape the cache stores. Classification lives here because it
    needs each file's resolved path, which is I/O.
    """
    items = []
    truncated = False
    budget = _WalkBudget()
    try:
        for entry, rel, resolved_dir in _iter_video_entries(folder, recursive, budget):
            try:
                st = os.stat(entry.path)
            except OSError:
                continue
            # A symlinked file resolves somewhere else; anything else lives
            # in its (already resolved) folder.
            if resolved_dir is not None and not entry.is_symlink():
                resolved = os.path.join(resolved_dir, entry.name)
            else:
                resolved = None
            items.append({"name": rel, "path": entry.path,
                          "size": st.st_size, "mtime": st.st_mtime,
                          "_ext": _suffix(entry.name), "_resolved": resolved})
            if len(items) >= _LIB_CACHE_CAP:
                truncated = True
                break
    except OSError as exc:
        log.warning("Library folder walk failed: %s", exc)
        return {"items": [], "exts": [], "truncated": False, "error": "could not read folder"}
    truncated = truncated or budget.exhausted

    _classify_items(items)

    exts = sorted({i["_ext"].lstrip(".") for i in items})
    return {"items": items, "exts": exts, "truncated": truncated, "error": None}


def _cached_listing(folder: Path, recursive: bool, force: bool = False) -> dict:
    """Return the walked+classified listing for a folder, from cache if fresh.

    Each folder has its own build lock, so two clients asking for the same
    cold folder do not both walk it, while a slow walk of one folder never
    blocks listings of another.
    """
    key = (str(folder), bool(recursive))

    def _fresh():  # caller holds _lib_cache_lock
        hit = _lib_cache.get(key)
        if hit and not force and (time.monotonic() - hit["at"]) < _LIB_CACHE_TTL_S:
            return hit
        return None

    asked = time.monotonic()
    with _lib_cache_lock:
        hit = _fresh()
        if hit:
            return hit
        key_lock = _lib_key_locks.setdefault(key, threading.Lock())

    with key_lock:
        with _lib_cache_lock:
            hit = _lib_cache.get(key)
            # Built by another request while this one waited: use it, even
            # for a forced refresh, since it started after this was asked.
            # Strictly later: on Windows the clock ticks about every 15 ms, so
            # an earlier build can share this request's timestamp.
            if hit and hit["at"] > asked:
                return hit
            hit = _fresh()
            if hit:
                return hit
        now = time.monotonic()
        built = _walk_and_classify(folder, recursive)
        built["at"] = now
        with _lib_cache_lock:
            _lib_cache[key] = built
            # Bound the table: drop the least recently built entries.
            if len(_lib_cache) > _LIB_CACHE_MAX_FOLDERS:
                for stale in sorted(_lib_cache, key=lambda k: _lib_cache[k]["at"])[
                        :len(_lib_cache) - _LIB_CACHE_MAX_FOLDERS]:
                    _lib_cache.pop(stale, None)
            for k in [k for k in _lib_key_locks if k not in _lib_cache and k != key]:
                if not _lib_key_locks[k].locked():
                    _lib_key_locks.pop(k, None)
        return built


def _parse_ext_filter(ext_raw: str):
    """"mp4, .MKV" (already lowercased) becomes {".mp4", ".mkv"}; empty means no filter."""
    if not ext_raw:
        return None
    return {("." + e.lstrip(".")) for e in ext_raw.split(",") if e.strip()}

_DIGITS = re.compile(r"(\d+)")


def _natural_key(name: str) -> list:
    """Sort key where numbers compare as numbers: clip2 sorts before clip10."""
    return [int(part) if part.isdigit() else part for part in _DIGITS.split(name.lower())]


def _name_matches(name: str, q: str) -> bool:
    """Every word in the query must appear in the name, in any order."""
    low = name.lower()
    return all(word in low for word in q.split())


def _filter_library_items(all_items, allowed_exts, q, min_size, max_size, kind):
    """Apply the search and filter query params to a cached listing.

    Returns new public item dicts (the cache's private keys such as _ext are
    not copied). Compressed items carry their source, originals their
    "compressed" flag.
    """
    items = []
    for i in all_items:
        if allowed_exts is not None and i["_ext"] not in allowed_exts:
            continue
        if q and not _name_matches(i["name"], q):
            continue
        if min_size is not None and i["size"] < min_size:
            continue
        if max_size is not None and i["size"] > max_size:
            continue
        ikind = i["kind"]
        if kind != "all" and ikind != kind:
            continue
        item = {"name": i["name"], "path": i["path"],
                "size": i["size"], "mtime": i["mtime"], "kind": ikind}
        if ikind == "compressed":
            item["source"] = i.get("source")
        else:
            item["compressed"] = i.get("compressed", False)
        items.append(item)
    return items


def _sort_library_items(items, sort: str, order: str) -> None:
    """Sort in place by name, size or date (anything else sorts by date)."""
    key = {"name": lambda x: _natural_key(x["name"]),
           "size": lambda x: x["size"],
           "date": lambda x: x["mtime"]}.get(sort, lambda x: x["mtime"])
    items.sort(key=key, reverse=(order != "asc"))


def _filter_by_label_and_mode(items: list, label: str, mode: str) -> list:
    if label:
        items = [i for i in items if label in i["labels"]]
    if mode:
        items = [i for i in items if i["mode"] == mode]
    return items
