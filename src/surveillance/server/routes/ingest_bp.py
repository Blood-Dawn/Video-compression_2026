"""
src/surveillance/server/routes/ingest_bp.py - chunked, resumable upload (R6 Track B, the M4
ingest tail).

Why not /api/upload: a phone on flaky Wi-Fi that retries a plain multipart POST
restarts at byte 0. This protocol resumes where the connection died:

    POST /api/upload/begin   {"name": "clip.mp4", "size": N}
        -> {"upload_id": hex, "offset": 0, "chunk_hint": 1048576}
    POST /api/upload/chunk?upload_id=X&offset=K   (raw bytes body)
        -> {"offset": K+len}    or 409 {"offset": current} when K is stale;
           the 409 IS the resume mechanism: the client reseeks and continues.
    GET  /api/upload/status?upload_id=X -> {"offset": current}
    POST /api/upload/finish  {"upload_id": X, "sha256": hex}
        -> verifies size, whole-file hash, and a decodable video stream, then
           moves the file into the same uploads folder the classic route uses
           and returns {"ok", "path", "filename"} for /api/start.

Temp parts live under data_dir()/upload_tmp/<upload_id>.part with a JSON
sidecar; upload_id is server-minted hex, so no client string ever becomes a
path. Author: Bloodawn (KheivenD), 2026-08-17 (R6 Track B).
"""

import collections
import hashlib
import json
import os
import re as _re
import subprocess
import threading
import time
import uuid
from pathlib import Path

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import RequestEntityTooLarge

from surveillance.server.security import device_tokens as _device_tokens
from surveillance.server.security.auth import current_device_id, refuse_device_token
from surveillance.server.logging_setup import log
from surveillance.server.security import path_safety as _ps
from surveillance.server.services import upload_sources as _upload_sources
from surveillance.server.services import autocompress_runner as _ac
from surveillance.server.routes.files_bp import _ALLOWED_EXTENSIONS, _upload_dir
from surveillance.media.ffmpeg import ffprobe_path, LOCAL_INPUT_PROTOCOLS
from surveillance.storage.paths import data_dir
from surveillance.storage import upload_limits as _limits

ingest_bp = Blueprint("ingest", __name__)

_ID_RE = _re.compile(r"^[a-f0-9]{16,32}$")
# The per-upload size cap is configurable (surveillance/storage/upload_limits.py, default 8 GB).
_MAX_CHUNK_BYTES = 16 * 1024 * 1024  # one chunk body is read into memory
CHUNK_HINT = 1024 * 1024

# Two guards:
#
# 1. A per-upload_id lock around the chunk route's read-check-write. Without
#    it, two concurrent chunks both read the same size, both pass the offset
#    check and both append, so the file can exceed the declared size.
#
# 2. Abandoned uploads (killed app, picker cancelled after /begin) would leave
#    their .part/.json pair forever. _sweep_stale_uploads() runs at the top of
#    every /begin, so no scheduler thread is needed.
_UPLOAD_TTL_SECONDS = 48 * 60 * 60  # an abandoned upload is stale after 2 days
_locks_guard = threading.Lock()
_upload_locks: dict[str, threading.Lock] = {}


def _lock_for(upload_id: str) -> threading.Lock:
    """One lock per upload_id, created under _locks_guard so two requests
    cannot create different Locks for the same id."""
    with _locks_guard:
        lock = _upload_locks.get(upload_id)
        if lock is None:
            lock = threading.Lock()
            _upload_locks[upload_id] = lock
        return lock


def _forget_lock(upload_id: str) -> None:
    """Drop a finished upload's lock so the dict stays bounded."""
    with _locks_guard:
        _upload_locks.pop(upload_id, None)


def _sweep_stale_uploads() -> None:
    """Best-effort cleanup of .part/.json pairs from uploads nobody ever
    finished. Never raises: a cleanup bug must not break a real upload."""
    try:
        tmp_dir = _tmp_dir()
        if not tmp_dir.exists():
            return
        cutoff = time.time() - _UPLOAD_TTL_SECONDS
        # The sidecar is written once at /begin, so the .part file's mtime is
        # what shows a resumed upload is still alive. A .part whose sidecar
        # never got written is swept by its own age.
        upload_ids = {p.stem for p in tmp_dir.glob("*.json")} | {p.stem for p in tmp_dir.glob("*.part")}
        for upload_id in upload_ids:
            meta_path = tmp_dir / f"{upload_id}.json"
            part_path = tmp_dir / f"{upload_id}.part"
            try:
                newest = max(p.stat().st_mtime for p in (meta_path, part_path) if p.exists())
                if newest >= cutoff:
                    continue
                lock = _lock_for(upload_id)
                # A chunk being written holds this lock; skip it rather than
                # delete the file under it.
                if not lock.acquire(blocking=False):
                    continue
                try:
                    part_path.unlink(missing_ok=True)
                    meta_path.unlink(missing_ok=True)
                finally:
                    lock.release()
                _forget_lock(upload_id)
                log.info("Swept stale upload: id=%s (older than %ds)", upload_id, _UPLOAD_TTL_SECONDS)
            except (OSError, ValueError):
                continue  # one bad entry does not stop the sweep
    except OSError as exc:
        log.debug("Stale upload sweep skipped: %s", exc)


def _safe_leaf_name(raw: str, fallback: str = "upload.mp4") -> str:
    """Return just the filename component of an untrusted client-supplied
    name, treating BOTH '/' and '\\' as directory separators on every OS.

    Path(...).name only strips the host's separator, so on a POSIX host
    (Docker/AppImage builds) "..\\..\\escape\\clip.mp4" would come back
    unchanged as one literal filename.
    """
    normalized = str(raw).replace("\\", "/")
    leaf = Path(normalized).name.strip()
    # Path.name is empty for "", ".", ".." and all-separator strings.
    return leaf if leaf not in ("", ".", "..") else fallback


def _tmp_dir() -> Path:
    d = data_dir() / "upload_tmp"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _paths(upload_id: str):
    d = _tmp_dir()
    return d / f"{upload_id}.part", d / f"{upload_id}.json"


def _load_meta(upload_id: str):
    if not _ID_RE.match(upload_id or ""):
        return None
    part, meta = _paths(upload_id)
    try:
        return json.loads(meta.read_text(encoding="utf-8")), part
    except (OSError, json.JSONDecodeError):
        return None


def _discard(upload_id: str, part: Path) -> None:
    """Delete an upload's part file and sidecar and forget its lock."""
    part.unlink(missing_ok=True)
    _paths(upload_id)[1].unlink(missing_ok=True)
    _forget_lock(upload_id)


def _verify_video(path: Path) -> bool:
    """ffprobe decode check, same bar every other ingest path applies."""
    try:
        proc = subprocess.run(
            [ffprobe_path(), *LOCAL_INPUT_PROTOCOLS, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=30,
        )
        return proc.returncode == 0 and "video" in (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return False


@ingest_bp.route("/api/upload/begin", methods=["POST"])
def api_upload_begin():
    _sweep_stale_uploads()
    data = request.get_json(silent=True) or {}
    name = _safe_leaf_name(data.get("name", ""), fallback="")
    try:
        size = int(data.get("size", 0))
    except (TypeError, ValueError):
        size = 0
    suffix = Path(name).suffix.lower()
    if not name or suffix not in _ALLOWED_EXTENSIONS:
        return jsonify({"error": f"File type {suffix or '?'} not allowed"}), 400
    cap_gb = _limits.max_upload_gb()
    if size <= 0 or size > _limits.max_upload_bytes():
        return jsonify({"error": f"size must be positive and under {_limits.describe(cap_gb)}"}), 400
    upload_id = uuid.uuid4().hex[:24]
    part, meta = _paths(upload_id)
    part.write_bytes(b"")
    meta.write_text(json.dumps({"name": name, "size": size}), encoding="utf-8")
    log.info("Chunked upload begun: %s (%d bytes) id=%s", name, size, upload_id)
    return jsonify({"upload_id": upload_id, "offset": 0, "chunk_hint": CHUNK_HINT})


@ingest_bp.route("/api/upload/status", methods=["GET"])
def api_upload_status():
    got = _load_meta(request.args.get("upload_id", ""))
    if got is None:
        return jsonify({"error": "unknown upload_id"}), 404
    _meta, part = got
    return jsonify({"offset": part.stat().st_size if part.exists() else 0})


@ingest_bp.route("/api/upload/limit", methods=["GET", "POST"])
def api_upload_limit():
    """Read or change the per-file upload size cap (GB, default 8).

    Changing it needs the dashboard password, not a device token: a stolen
    phone token must not be able to lift the guard that protects the disk.
    """
    if request.method == "GET":
        return jsonify({"config": _limits.public_config()})
    refusal = refuse_device_token(
        "Changing the upload limit requires the dashboard password, not a device token.")
    if refusal is not None:
        return refusal
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or "max_upload_gb" not in data:
        return jsonify({"error": "Request body must be a JSON object with max_upload_gb"}), 400
    ok, error, cfg = _limits.save_max_upload_gb(data["max_upload_gb"])
    if not ok:
        return jsonify({"error": error, "config": cfg}), 400
    return jsonify({"ok": True, "config": cfg})


@ingest_bp.route("/api/upload/chunk", methods=["POST"])
def api_upload_chunk():
    upload_id = request.args.get("upload_id", "")
    got = _load_meta(upload_id)
    if got is None:
        return jsonify({"error": "unknown upload_id"}), 404
    meta, part = got
    try:
        offset = int(request.args.get("offset", "-1"))
    except (TypeError, ValueError):
        offset = -1
    if request.content_length is not None and request.content_length > _MAX_CHUNK_BYTES:
        return jsonify({"error": "chunk too large"}), 413
    # Also bounds a body sent without a Content-Length (chunked transfer).
    request.max_content_length = _MAX_CHUNK_BYTES
    try:
        blob = request.get_data(cache=False)
    except RequestEntityTooLarge:
        return jsonify({"error": "chunk too large"}), 413
    if not blob:
        return jsonify({"error": "empty chunk"}), 400
    # The read-check-write sequence is the critical section.
    with _lock_for(upload_id):
        current = part.stat().st_size if part.exists() else 0
        if offset != current:
            # Stale offset after a dropped connection: the 409 is the resume
            # protocol.
            return jsonify({"offset": current}), 409
        if current + len(blob) > int(meta.get("size", 0)):
            return jsonify({"error": "more bytes than declared at begin"}), 413
        with open(part, "ab") as fh:
            fh.write(blob)
            fh.flush()
            os.fsync(fh.fileno())
        return jsonify({"offset": current + len(blob)})


# Answers of finished uploads, so a phone retrying a finish whose reply it lost
# gets the same success instead of "unknown upload_id".
_FINISHED: "collections.OrderedDict[str, dict]" = collections.OrderedDict()
_FINISHED_MAX = 64


@ingest_bp.route("/api/upload/finish", methods=["POST"])
def api_upload_finish():
    data = request.get_json(silent=True) or {}
    upload_id = str(data.get("upload_id", ""))
    # Hashing a large part takes seconds; a retry must wait for the first
    # finisher instead of racing it on the same file.
    with _lock_for(upload_id):
        done = _FINISHED.get(upload_id)
        if done is not None:
            return jsonify(done)
        return _finish_upload(upload_id, data)


def _finish_upload(upload_id: str, data: dict):
    got = _load_meta(upload_id)
    if got is None:
        _forget_lock(upload_id)  # a made-up id must not leave a lock behind
        return jsonify({"error": "unknown upload_id"}), 404
    meta, part = got
    declared = int(meta.get("size", 0))
    actual = part.stat().st_size if part.exists() else 0
    if actual != declared:
        return jsonify({"error": f"incomplete: have {actual} of {declared} bytes",
                        "offset": actual}), 400
    claimed = str(data.get("sha256", "")).lower()
    h = hashlib.sha256()
    with open(part, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    if not claimed or h.hexdigest() != claimed:
        # Corruption in transit makes the part untrustworthy at any offset, so
        # discard it instead of letting a resume preserve the damage.
        _discard(upload_id, part)
        return jsonify({"error": "sha256 mismatch; upload discarded, start over"}), 400
    if not _verify_video(part):
        _discard(upload_id, part)
        return jsonify({"error": "not a decodable video; upload discarded"}), 400
    with open(part, "rb") as fh:
        head = fh.read(64)
    if _ps.looks_like_text_playlist(head):
        _discard(upload_id, part)
        return jsonify({"error": "that file is a playlist, not a video; upload discarded"}), 400
    upload_dir = _upload_dir()
    safe_name = _safe_leaf_name(meta.get("name", "upload.mp4"))
    stem, suffix = Path(safe_name).stem, Path(safe_name).suffix
    dest = _ps.claim_unique_path(upload_dir, stem, suffix)
    part.replace(dest)
    _paths(upload_id)[1].unlink(missing_ok=True)
    _forget_lock(upload_id)
    from_device = _sending_device_name()
    if from_device:
        _upload_sources.record(str(dest), from_device)
        _note_arrival(dest, from_device)
    log.info("Chunked upload finished: %s (%d bytes)", dest.name, declared)
    result = {"ok": True, "path": str(dest), "filename": dest.name,
              "from_device": from_device,
              # The phone then starts no job of its own for this file.
              "server_compresses": _ac.is_watching(dest)}
    _FINISHED[upload_id] = result
    while len(_FINISHED) > _FINISHED_MAX:
        _FINISHED.popitem(last=False)
    return jsonify(result)


def _sending_device_name() -> str | None:
    """The paired phone's shown name when a device token sent this request."""
    try:
        device_id = current_device_id()
        if not device_id:
            # Auth may be off (a localhost-only dashboard), so nothing checked
            # the phone's token on the way in. It still sends one: use it.
            header = request.headers.get("Authorization", "")
            if not header.lower().startswith("bearer "):
                return None
            rec = _device_tokens.verify_token(header[7:].strip())
            if rec is None:
                return None
            device_id = rec.id
        reported = "".join(ch for ch in request.headers.get("X-SVCS-Device-Name", "")
                           if ch.isprintable()).strip()
        for rec in _device_tokens.list_tokens():
            if rec.id == device_id:
                # A name the operator typed wins; otherwise the phone's own
                # name (the stored label may still be the "waiting" placeholder).
                if getattr(rec, "custom_label", False) and rec.label:
                    name = rec.label
                else:
                    name = rec.device_name or reported or rec.label
                return (name or "Phone").strip()[:64] or "Phone"
    except Exception:  # noqa: BLE001 - a label must never fail an upload
        return "Phone"
    return "Phone"


# Phone arrivals: the dashboard polls this to pop up "New clip from <phone>".
# In memory only; a restart just means no pop-up for clips sent before it.
_arrivals: "collections.deque[dict]" = collections.deque(maxlen=50)
_arrivals_lock = threading.Lock()
_arrival_seq = 0


def _note_arrival(dest: Path, device: str) -> None:
    global _arrival_seq
    with _arrivals_lock:
        _arrival_seq += 1
        _arrivals.append({"seq": _arrival_seq, "name": dest.name, "path": str(dest),
                          "device": device, "at": time.time()})


@ingest_bp.route("/api/upload/arrivals", methods=["GET"])
def api_upload_arrivals():
    """Phone uploads newer than ``since``. since<0 (the default) returns only
    the latest sequence number, so a freshly opened dashboard starts quiet."""
    try:
        since = int(request.args.get("since", "-1"))
    except (TypeError, ValueError):
        since = -1
    with _arrivals_lock:
        latest = _arrival_seq
        items = [] if since < 0 else [a for a in _arrivals if a["seq"] > since]
    return jsonify({"latest": latest, "items": items})


@ingest_bp.route("/api/upload/folder", methods=["GET"])
def api_upload_folder():
    """Where phone uploads land, for the Library's Phone uploads button."""
    return jsonify({"folder": str(_upload_dir())})
