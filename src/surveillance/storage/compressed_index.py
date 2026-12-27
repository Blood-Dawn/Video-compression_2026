"""
"Already compressed" index for auto-compress (R3.1a).

A small persistent JSON index, under the app-data dir, that answers "have we
already compressed this source video, and where is the output?" so the
auto-compress daemon never recompresses a clip it already did (and never
recompresses its own outputs). It is keyed by a source SIGNATURE built from the
absolute path + size + mtime, so replacing a file at the same path (different
content) invalidates the entry and the file is treated as new.

Public API:
  signature(source) -> str
  record(source, output, preset, mode=None) -> dict
  lookup(source) -> entry | None      (only if the current signature matches)
  is_compressed(source) -> bool       (entry matches AND output still exists)
  prune_missing() -> int              (drops entries whose output is gone)
  classify(path) -> "original" | "compressed"
  compressed_subdir(output_dir, create=True) -> Path

Every function accepts an optional ``index_path`` so tests can isolate the file.

Author: Bloodawn (KheivenD), 2026-06-05 (R3.1a - already-compressed index).
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path

from surveillance.storage import paths as _paths

log = logging.getLogger(__name__)

INDEX_FILENAME = "compressed_index.json"
# The dedicated subfolder name auto-compress writes outputs into. Anything under
# a folder with this name is classified "compressed" without needing the index.
COMPRESSED_DIRNAME = "compressed"
SCHEMA_VERSION = 1

# A file name the encoder writes (see roi_encoder._unique_segment_path), with or
# without the mode (clips made before 4.2 have none).
OUTPUT_NAME_RE = re.compile(
    r"_(?:mode[0-3]_)?\d{8}T\d{6}Z(?:_\d+)?\.mp4(?:\.enc)?$", re.IGNORECASE)

# Serialises read-modify-write of the index across threads (the auto-compress
# daemon's record() and retention's prune_missing() can run concurrently).
_index_lock = threading.Lock()

# lookup() and classify() run once per file on every auto-compress scan, so
# re-parsing the whole index each time made a scan quadratic in library size.
# Read-only callers share one parsed copy, keyed on the index file's path,
# mtime and size; writers (record, prune_missing) always re-read under
# _index_lock.
_read_cache: tuple = (None, {}, frozenset())


def _index_file(index_path: Path | None = None) -> Path:
    return Path(index_path) if index_path is not None else _paths.state_file(INDEX_FILENAME)


def _load(index_path: Path | None = None) -> dict:
    p = _index_file(index_path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("entries"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"schema": SCHEMA_VERSION, "entries": {}}


def _save(data: dict, index_path: Path | None = None) -> None:
    p = _index_file(index_path)
    tmp = p.with_name(p.name + ".tmp")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, p)
    except OSError as exc:  # best effort; never crash a compress
        log.warning("Could not save the compressed index %s: %s", p, exc)
        try:
            tmp.unlink()
        except OSError:
            pass


def _entries_for_read(index_path: Path | None = None) -> "tuple[dict, frozenset]":
    """(entries, recorded output paths) for read-only callers. Do not mutate."""
    global _read_cache
    p = _index_file(index_path)
    try:
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        key = None
    cached_key, entries, outputs = _read_cache
    if key is not None and key == cached_key:
        return entries, outputs
    entries = _load(index_path)["entries"]
    outputs = frozenset(out for e in entries.values() for out in entry_outputs(e))
    if key is not None:
        _read_cache = (key, entries, outputs)
    return entries, outputs


def entry_outputs(entry) -> list:
    """Every output path an index entry names, oldest first.

    One source compressed several times (say in modes 1, 2 and 3) keeps all of
    its files here; ``output`` is the newest. Entries written before 4.2 have
    ``output`` only.
    """
    if not isinstance(entry, dict):
        return []
    found = entry.get("outputs")
    found = [o for o in found if isinstance(o, str) and o] if isinstance(found, list) else []
    newest = entry.get("output")
    if isinstance(newest, str) and newest and newest not in found:
        found.append(newest)
    return found


def _resolved(source) -> Path:
    return Path(source).resolve()


def signature(source) -> str:
    """Return a stable signature for a source file: ``<path>|<size>|<mtime>``.

    The signature changes whenever the file at that path is replaced (size or
    mtime differs), so a re-saved clip is treated as a new file. Returns a
    path-only signature if the file is missing (so lookups simply miss).
    """
    p = _resolved(source)
    try:
        st = p.stat()
        return f"{p}|{st.st_size}|{int(st.st_mtime)}"
    except OSError:
        return f"{p}|0|0"


def record(source, output, preset: str | None = None,
           mode: str | None = None, when: float | None = None,
           index_path: Path | None = None,
           output_bytes: int | None = None,
           outputs=None) -> dict:
    """Record that ``source`` was compressed to ``output``. Returns the entry.

    ``output_bytes`` is the combined size of every file the job wrote. A job
    split into segments has several outputs but ``output`` names only the
    newest, so the saving would be measured against one segment without it.

    ``outputs`` lists all of those files. Files from earlier runs on the same
    source that are still on disk are kept alongside them.
    """
    sig = signature(source)
    entry = {
        "source": str(_resolved(source)),
        "signature": sig,
        "output": str(_resolved(output)),
        "preset": preset,
        "mode": mode,
        "when": when if when is not None else time.time(),
    }
    if output_bytes is not None and output_bytes > 0:
        entry["output_bytes"] = int(output_bytes)
    # Locked read-modify-write so a concurrent prune_missing()/record() cannot
    # clobber the file and lose entries.
    with _index_lock:
        data = _load(index_path)
        kept = [o for o in entry_outputs(data["entries"].get(sig)) if Path(o).is_file()]
        made = [str(_resolved(o)) for o in (outputs or [])]
        entry["outputs"] = list(dict.fromkeys(kept + made + [entry["output"]]))
        data["entries"][sig] = entry
        _save(data, index_path)
    return entry


def prune_missing(index_path: Path | None = None) -> int:
    """Drop entries whose recorded output file no longer exists. Returns count.

    Locked read-modify-write (shares ``_index_lock`` with ``record``), so
    retention's post-purge pruning never races the auto-compress daemon's
    recording. Best effort - never raises.
    """
    try:
        with _index_lock:
            data = _load(index_path)
            entries = data.get("entries", {})
            dead, repointed = [], False
            for sig, e in entries.items():
                if _output_exists(e):
                    continue
                left = [o for o in entry_outputs(e) if Path(o).is_file()]
                if not left:
                    dead.append(sig)
                    continue
                # The newest file is gone but an earlier one survives.
                e["output"], e["outputs"] = left[-1], left
                e.pop("output_bytes", None)
                repointed = True
            if not dead and not repointed:
                return 0
            for sig in dead:
                entries.pop(sig, None)
            _save(data, index_path)
            return len(dead)
    except OSError:
        return 0


def _output_exists(entry) -> bool:
    """True when an index entry names an output file that is still on disk.

    A non-dict entry or a non-string output (a damaged or hand-edited index)
    counts as missing, so it is pruned instead of failing the whole pass.
    """
    out = entry.get("output") if isinstance(entry, dict) else None
    return isinstance(out, str) and bool(out) and Path(out).is_file()


def lookup(source, index_path: Path | None = None):
    """Return the recorded entry for ``source`` if its CURRENT signature matches,
    else None. (A replaced file has a new signature and will not match.)"""
    entries, _outputs = _entries_for_read(index_path)
    entry = entries.get(signature(source))
    # A copy, so a caller editing the entry cannot change the shared cache.
    # A non-dict value (a damaged or hand-edited index) counts as no entry;
    # passing it through made is_compressed call .get on a string.
    return dict(entry) if isinstance(entry, dict) else None


def is_compressed(source, index_path: Path | None = None) -> bool:
    """True only if a matching entry exists AND its output file still exists.

    If the recorded output was deleted, the source is treated as not-compressed
    so it can be redone.
    """
    entry = lookup(source, index_path)
    if not entry:
        return False
    out = entry.get("output", "")
    try:
        return bool(out) and Path(out).is_file()
    except OSError:
        return False


def classify(path, index_path: Path | None = None, root=None) -> str:
    """Classify a path as "compressed" or "original".

    A path is "compressed" if it lives under a ``compressed`` folder (where
    auto-compress writes), or if the index recorded it as an output. Everything
    else is an "original". With ``root`` (the folder auto-compress writes
    into), only folders below it count, so footage kept under a parent folder
    that happens to be called "Compressed" is not mistaken for an output.
    """
    p = _resolved(path)
    parts = p.parts
    if root is not None:
        try:
            parts = p.relative_to(_resolved(root)).parts
        except ValueError:
            parts = ()
    if COMPRESSED_DIRNAME in {part.lower() for part in parts}:
        return "compressed"
    _entries, outputs = _entries_for_read(index_path)
    return "compressed" if str(p) in outputs else "original"


def compressed_subdir(output_dir, create: bool = True) -> Path:
    """Return ``<output_dir>/compressed`` (the auto-compress output location).

    Kept separate from the watched source set so the daemon never recompresses
    its own outputs.
    """
    d = Path(output_dir) / COMPRESSED_DIRNAME
    if create:
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:  # pragma: no cover
            pass
    return d
