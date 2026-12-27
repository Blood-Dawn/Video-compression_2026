"""
AES-256 key generation and per-segment encrypt / decrypt.
Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - blueprints).
"""

import os
import time
import unicodedata
import uuid
from urllib.parse import quote
from pathlib import Path
from flask import Blueprint, jsonify, request, Response

from surveillance.server.state import (_state_lock, _status)
from surveillance.server.logging_setup import log
from surveillance.server.security.auth import password_only
from surveillance.server.security.path_safety import _safe_filename, allowed_media_roots
from surveillance.server.services.cloud_detection import _default_output_dir, _detect_onedrive_root
from surveillance.server.services.db_helpers import _get_db_path
from surveillance.storage.db import (get_connection, initialize_database)
from surveillance.storage.db.schema import add_missing_columns

from surveillance.media.video_formats import ALL_INGEST_EXTS as _ALL_INGEST_EXTS
_VIDEO_EXTS = frozenset(e.lower() for e in _ALL_INGEST_EXTS)

# Optional backend: keygen/encrypt/decrypt return 503 when cryptography is missing.
try:
    from surveillance.crypto.encryption import (
        decrypt_file as _decrypt_file,
        encrypt_file as _encrypt_file,
        generate_key as _generate_key,
        is_available as _crypto_installed,
    )
    # The module imports even without cryptography; is_available says whether it works.
    _CRYPTO_AVAILABLE = _crypto_installed()
except ImportError:
    _CRYPTO_AVAILABLE = False
    _decrypt_file = _encrypt_file = _generate_key = None

# Repo root (.../src/surveillance/server/routes/<bp>_bp.py -> parents[4]).
_ROOT = Path(__file__).resolve().parents[4]

# Read size for streaming a decrypted clip back to the browser.
_STREAM_CHUNK = 64 * 1024
_INLINE_MAX_BYTES = 64 * 1024 * 1024
_STAGE_PREFIX = ".svcs-dec-"          # marks a staged plaintext file we own
_STAGE_MAX_AGE_S = 3600                # older staged files are leftovers of a crash

encryption_bp = Blueprint("encryption", __name__)

@encryption_bp.route("/api/keygen", methods=["POST"])
@password_only
def api_keygen():
    """Generate a fresh 32-byte AES-256 key and save it as <output_dir>/camera.key.

    POST body (JSON, optional):
      { "filename": "camera.key", "overwrite": false }

    An existing key file is never replaced by default: the route answers 409
    with ``exists: true`` and the dashboard asks the user to confirm. Only a
    request with ``"overwrite": true`` (the JSON boolean, sent after that
    confirmation) replaces it, and the old key is first renamed to
    ``<name>.replaced-<timestamp>`` so clips encrypted with it stay
    recoverable. A lost AES-GCM key cannot be rebuilt.

    Returns:
      { "path": "C:/...outputs/camera.key", "size": 32, "backup": null }
    """
    if not _CRYPTO_AVAILABLE:
        return jsonify({"error": "cryptography package not installed"}), 503

    body      = request.get_json(silent=True) or {}
    raw_name  = body.get("filename") or "camera.key"
    overwrite = body.get("overwrite") is True

    # Sanitize filename - strip directories, allow only safe characters
    try:
        safe_name = _safe_filename(raw_name)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not safe_name.endswith(".key"):
        safe_name = safe_name + ".key"

    with _state_lock:
        cfg = _status.get("config", {})
    out_dir = Path(cfg.get("output_dir") or _default_output_dir()).resolve()
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log.error("Could not create the key folder %s: %s", out_dir, exc)
        return jsonify({"error": "Could not create the output folder for the key"}), 500
    key_path = out_dir / safe_name

    backup = None
    if overwrite and key_path.exists():
        backup = key_path.with_name(
            f"{key_path.name}.replaced-{time.strftime('%Y%m%d-%H%M%S')}")
        os.replace(key_path, backup)
        log.warning("Replacing key file %s at the user's request; old key kept as %s",
                    key_path, backup)

    key = _generate_key()
    try:
        _write_new_key_file(key_path, key)
    except FileExistsError:
        return jsonify({
            "error": f"A key named {safe_name} already exists. Replacing it makes "
                     "clips encrypted with it unreadable unless you keep the old key.",
            "exists": True,
            "path": str(key_path),
        }), 409
    log.info("Generated new AES-256 key file: %s", key_path)
    return jsonify({"path": str(key_path), "size": len(key),
                    "backup": str(backup) if backup else None})


def _write_new_key_file(key_path: Path, key: bytes) -> None:
    """Create ``key_path`` holding ``key``; raise FileExistsError if it exists.

    O_EXCL makes the existence check and the create one step, so two clicks
    cannot both write. Mode 0o600 applies at creation, so the raw key is
    never readable by other local users, even briefly (POSIX; Windows ignores
    the mode). O_BINARY stops the Windows CRT from rewriting 0x0A bytes.
    """
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(key_path, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(key)
    except BaseException:
        key_path.unlink(missing_ok=True)
        raise


def _safe_segment_roots() -> list[Path]:
    """Directories the user may encrypt/decrypt files from (and descendants).

    The same media roots every other file route trusts (output, library and
    encrypted folders from Setup, the per-user Videos folder, the repo's
    data/ and outputs/), plus the auto-detected OneDrive root. Using the
    shared list means an encrypted folder picked in Setup is honored here
    too, and the repo source tree is not trusted.

    Author: Bloodawn (KheivenD), 2026-05-03 (decrypt path fix).
    """
    roots: list[Path] = list(allowed_media_roots())
    # Detection probes the registry and filesystem; a failure there must not
    # block decrypting a local file.
    try:
        od_root, _ = _detect_onedrive_root(prefer_business=True)
        if od_root is not None:
            roots.append(od_root.resolve())
    except Exception as exc:  # noqa: BLE001
        log.debug("OneDrive root detection failed: %s", exc)
    # De-dup by string, preserving order.
    return list({str(r): r for r in roots if str(r)}.values())


def _path_under_any(p: Path, roots: list[Path]) -> bool:
    """True if `p` equals or is under any of `roots` (after resolve)."""
    try:
        p_res = p.resolve()
    except OSError:
        return False
    return any(p_res == r or r in p_res.parents for r in roots)


# request helpers shared by /api/encrypt and /api/decrypt
#
# Each returns (value, error_response). A handler keeps its early returns:
#     value, err = helper(...)
#     if err:
#         return err
# so the order of the checks, and with it every status code, is the order the
# handler calls them in.


def _parse_crypto_request():
    """Read file_path, password and key_file from the JSON body.

    Returns ((file_path, password, key_file), None), or (None, 400 response).
    """
    body = request.get_json(silent=True) or {}
    raw_path = body.get("file_path", "").strip()
    password = body.get("password") or None
    key_file = body.get("key_file") or None
    if not raw_path:
        return None, (jsonify({"error": "file_path is required"}), 400)
    if not password and not key_file:
        return None, (jsonify({"error": "Either password or key_file is required"}), 400)
    if password and key_file:
        return None, (jsonify({"error": "Provide either password or key_file, not both"}), 400)
    return (raw_path, password, key_file), None


def _trusted_path(raw_path, safe_roots, route):
    """Resolve raw_path and require it to sit under a trusted root (SEC-005).

    Returns (resolved_path, None), or (None, 403 response).
    """
    path = Path(raw_path).resolve()
    if not _path_under_any(path, safe_roots):
        log.warning("%s: rejected path outside trusted roots: %s (roots=%s)",
                    route, path, [str(r) for r in safe_roots])
        return None, (jsonify({
            "error": "file_path is outside the trusted folders. Allowed: "
                     + " | ".join(str(r) for r in safe_roots)
        }), 403)
    return path, None


def _read_key_file(key_file, safe_roots, route):
    """Read raw key bytes from a key file that sits under a trusted root.

    Returns (key_bytes, None); (None, None) when no key file was given;
    (None, 403 response) for a path outside the trusted roots; (None, 400
    response) when it cannot be read. SEC-005: without the confinement,
    either route would read an arbitrary file off disk as key material.
    """
    if not key_file:
        return None, None
    kf_path = Path(key_file).resolve()
    if not _path_under_any(kf_path, safe_roots):
        log.warning("%s: rejected key_file outside trusted roots: %s", route, kf_path)
        return None, (jsonify({"error": "key_file is outside the trusted folders"}), 403)
    try:
        return kf_path.read_bytes(), None
    except OSError as e:
        return None, (jsonify({"error": f"Cannot read key file: {e}"}), 400)


def _check_decrypt_source(enc_path):
    """404 for a missing file, 400 for anything that is not a .enc file."""
    if not enc_path.exists():
        return jsonify({"error": f"File not found: {enc_path.name}"}), 404   # name only, no full path
    if enc_path.suffix.lower() != ".enc":
        return jsonify({"error": "Only .enc files can be decrypted via this endpoint"}), 400
    return None


def _sweep_stale_staged(dec_dir):
    """Remove staged plaintext left by a crashed or killed server.

    Only our own marked files, and only once they are old enough that no
    live download can still be reading them.
    """
    cutoff = time.time() - _STAGE_MAX_AGE_S
    try:
        for f in dec_dir.iterdir():
            if (f.name.startswith(_STAGE_PREFIX) and f.is_file()
                    and not f.is_symlink() and f.stat().st_mtime < cutoff):
                f.unlink(missing_ok=True)
    except OSError as e:
        log.warning("api_decrypt: could not sweep stale staged plaintext in %s: %s", dec_dir, e)


def _prepare_decrypt_destination(enc_path):
    """Create <enc_dir>/Decrypted/ and pick a private staging path in it.

    Each request gets its own uniquely named file, so two downloads of the
    same clip never share (or delete) each other's plaintext. A symlinked
    Decrypted/ is refused so cleanup can never reach outside the folder.
    A copy kept by an older version of the route is cleared too.

    Returns (out_path, None), or (None, 500 response) when the folder cannot
    be created or is a symlink.
    """
    dec_dir = enc_path.parent / "Decrypted"
    try:
        dec_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return None, (jsonify({"error": f"Could not create Decrypted/ folder: {e}"}), 500)
    if dec_dir.is_symlink():
        return None, (jsonify({"error": "Could not use Decrypted/ folder: it is a symbolic link"}), 500)

    plain_name = enc_path.name[:-4] if enc_path.name.lower().endswith(".enc") else enc_path.stem

    # Clear a plaintext copy left by an earlier version, which kept it.
    try:
        legacy = dec_dir / plain_name
        if legacy.is_file() and not legacy.is_symlink():
            legacy.unlink()
    except OSError:
        pass
    _sweep_stale_staged(dec_dir)
    return dec_dir / f"{_STAGE_PREFIX}{uuid.uuid4().hex}-{plain_name}", None


def _run_decrypt(enc_path, password, raw_key, out_path):
    """Decrypt to out_path. Returns (out_path, None), (None, 403) when the key
    is wrong or the file was tampered with, (None, 500) for anything else."""
    try:
        out = _decrypt_file(
            enc_path,
            password=password,
            key=raw_key,
            output_path=out_path,
        )
    except RuntimeError as e:
        return None, (jsonify({"error": str(e)}), 403)
    except (ValueError, FileNotFoundError) as e:
        # A truncated .enc header or both credentials: the caller's input.
        return None, (jsonify({"error": str(e)}), 400)
    except Exception as e:  # noqa: BLE001
        return None, (jsonify({"error": f"Decryption failed: {e}"}), 500)
    return out, None


def _stream_file(path, size):
    """Yield path in _STREAM_CHUNK pieces, opening it lazily and stopping at size."""
    remaining = size
    with open(path, "rb") as fh:
        while remaining > 0:
            chunk = fh.read(min(_STREAM_CHUNK, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _discard_decrypted(out):
    """Delete this request's staged plaintext, then Decrypted/ if now empty.

    Never follows a symlinked folder. A failure is logged (the file is
    swept at the next decrypt once it is old enough), not silently dropped.
    """
    try:
        if out.parent.is_symlink() or out.is_symlink():
            log.warning("api_decrypt: refusing to delete %s (symbolic link)", out)
            return
        out.unlink(missing_ok=True)
    except OSError as e:
        log.warning("api_decrypt: could not delete decrypted copy %s: %s", out, e)
        return
    try:
        out.parent.rmdir()
    except OSError:
        pass  # not empty (another download in flight) or already gone


def _decrypted_response(enc_path, out):
    """Build the download response for a decrypted clip, then delete the copy.

    The plaintext only exists to be downloaded, so it never outlives the
    request. Small clips are read at once and deleted before the response is
    returned (no file handle outlives the request; an open handle blocks the
    delete on Windows). Larger clips stream in chunks and are deleted when
    the response closes, whether the download finished or the client left.
    """
    try:
        size = out.stat().st_size
        data = out.read_bytes() if size <= _INLINE_MAX_BYTES else None
    except OSError as e:
        _discard_decrypted(out)
        log.error("Could not read decrypted file: %s", e)
        return jsonify({"error": "Could not read the decrypted file"}), 500

    log.info("Decrypted %s (%d KB); plaintext copy is removed after download",
             enc_path.name, size // 1024)
    if data is not None:
        _discard_decrypted(out)
    resp = Response(
        data if data is not None else _stream_file(out, size),
        mimetype="video/mp4",
        headers={"Content-Length": str(size)},
    )
    resp.headers.set("Content-Disposition", "attachment", **_attachment_names(enc_path.stem))
    if data is None:
        resp.call_on_close(lambda: _discard_decrypted(out))
    return resp


def _attachment_names(name: str) -> dict:
    """Content-Disposition parameters for ``name``.

    A name outside latin-1 (CJK, Cyrillic, emoji) cannot go in a plain
    ``filename=``: the server would drop the connection after a full decrypt.
    Such a name gets an ASCII fallback plus the RFC 5987 ``filename*`` form.
    """
    try:
        name.encode("ascii")
        return {"filename": name}
    except UnicodeEncodeError:
        simple = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
        return {"filename": simple or "decrypted", "filename*": f"UTF-8''{quote(name)}"}


@encryption_bp.route("/api/decrypt", methods=["POST"])
def api_decrypt():
    """Decrypt an .enc segment and stream the plaintext back to the browser.

    POST body (JSON):
      {
        "file_path": "/absolute/path/to/segment.mp4.enc",
        "password":  "s3cr3t",        // mutually exclusive with key_file
        "key_file":  "/path/to/camera.key"  // mutually exclusive with password
      }

    The plaintext is staged at <enc_dir>/Decrypted/<name> only to be sent to
    the client, then deleted once the download finishes (planner 11.8). The
    .enc file is NOT deleted.

    Returns the video file as application/octet-stream (or video/mp4) with
    Content-Disposition: attachment so the browser saves/plays it.
    """
    if not _CRYPTO_AVAILABLE:
        return jsonify({"error": "cryptography package not installed"}), 503

    req, err = _parse_crypto_request()
    if err:
        return err
    raw_path, password, key_file = req

    # file_path and key_file must sit under output_dir, the project root, or
    # the OneDrive root (see _safe_segment_roots).
    safe_roots = _safe_segment_roots()
    enc_path, err = _trusted_path(raw_path, safe_roots, "api_decrypt")
    if err:
        return err
    err = _check_decrypt_source(enc_path)
    if err:
        return err
    raw_key, err = _read_key_file(key_file, safe_roots, "api_decrypt")
    if err:
        return err

    # The plaintext is staged in <enc_dir>/Decrypted/ and removed after the
    # download (see _decrypted_response); it is never left on disk.
    out_path, err = _prepare_decrypt_destination(enc_path)
    if err:
        return err
    out, err = _run_decrypt(enc_path, password, raw_key, out_path)
    if err:
        return err
    return _decrypted_response(enc_path, out)


def _check_encrypt_source(src_path):
    """404 for a missing file, 400 for a file that is already encrypted or is
    not a video.

    Only video files are encrypted here. The app-data folder is a trusted
    root for reading keys and clips, so without this check a client with API
    access could encrypt app state with a password it chose, then decrypt the
    result to read it back.
    """
    if not src_path.exists():
        return jsonify({"error": f"File not found: {src_path.name}"}), 404
    if src_path.suffix.lower() == ".enc":
        return jsonify({"error": "File is already encrypted (.enc)"}), 400
    if src_path.suffix.lower() not in _VIDEO_EXTS:
        return jsonify({"error": "Only video files can be encrypted here"}), 400
    return None


def _shared_enc_name(src_path) -> str:
    """Name for a .enc in a folder shared by clips from many places.

    Two clips from different folders can share a file name. When the plain
    name is already taken, the name carries a short hash of the source path,
    so the later encryption no longer replaces the earlier ciphertext and the
    same source always maps to the same name.
    """
    import hashlib
    tag = hashlib.sha256(str(src_path).encode("utf-8", "surrogatepass")).hexdigest()[:8]
    return f"{src_path.stem}.{tag}{src_path.suffix}.enc"


def _encrypt_target(src_path, safe_roots):
    """Choose the .enc destination and create its folder.

    The encrypted-output folder chosen in Setup wins, else a sibling
    "Encrypted/" next to the source. A cloud destination is only ever used
    when the user chose it. SEC-006: if that folder escapes the trusted
    roots, fall back to the sibling Encrypted/ next to the (already
    confined) source, so a .enc is never written to an arbitrary path.

    Returns ((target_enc_path, used_fallback), None), or (None, 500
    response) when the folder cannot be created.
    """
    with _state_lock:
        chosen_enc = (_status.get("config", {}).get("encrypted_dir") or "").strip()
    enc_subdir = Path(chosen_enc) if chosen_enc else src_path.parent / "Encrypted"
    used_fallback = False

    if not _path_under_any(enc_subdir.resolve(), safe_roots):
        log.warning("api_encrypt: encrypted_dir %s is outside the trusted roots; "
                    "writing to a sibling Encrypted/ instead", enc_subdir)
        enc_subdir = src_path.parent / "Encrypted"
        used_fallback = True
        chosen_enc = ""

    # The fallback can itself be a symlink that leads out of the trusted
    # roots, so it is checked after resolving, like the configured folder.
    if not _path_under_any(enc_subdir.resolve(), safe_roots):
        log.warning("api_encrypt: %s resolves outside the trusted roots", enc_subdir)
        return None, (jsonify({"error": "The Encrypted/ folder leads outside the "
                                        "trusted folders, so nothing was written"}), 403)

    try:
        enc_subdir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return None, (jsonify({"error": f"Could not create Encrypted/ folder: {e}"}), 500)
    target = enc_subdir / (src_path.name + ".enc")
    if chosen_enc and target.exists():
        # The plain name is taken, possibly by a clip from another folder.
        target = enc_subdir / _shared_enc_name(src_path)
    return (target, used_fallback), None


def _run_encrypt(src_path, password, raw_key, target_enc):
    """Encrypt src_path to target_enc, keeping the source file.

    Returns (enc_path, None), (None, 400) for bad arguments, (None, 500)
    for anything else.
    """
    try:
        enc_path = _encrypt_file(
            src_path,
            password=password,
            key=raw_key,
            delete_original=False,    # keep the source mp4
            output_path=target_enc,
        )
    except (ValueError, FileNotFoundError) as e:
        return None, (jsonify({"error": str(e)}), 400)
    except Exception as e:  # noqa: BLE001
        return None, (jsonify({"error": f"Encryption failed: {e}"}), 500)
    return enc_path, None


def _insert_encrypted_row(conn, src_path, enc_path):
    """Insert the .enc copy's row, cloning the original's metadata when the
    original has one."""
    # Clone the original row's metadata when it exists.
    add_missing_columns(conn)
    row = conn.execute(
        "SELECT timestamp, camera_id, target_detected, roi_count, "
        "       file_size, duration, object_type, "
        "       COALESCE(avg_sharpness, 0), sharpness_label, "
        "       COALESCE(object_classes, '[]'), dominant_color, "
        "       COALESCE(scene_type, 'unknown'), time_of_day, "
        "       COALESCE(vehicle_count, 0), COALESCE(person_count, 0), "
        "       mode, codec, codec_requested, crf "
        "FROM segments WHERE file_path = ?",
        (str(src_path),),
    ).fetchone()
    enc_size = enc_path.stat().st_size
    if row:
        conn.execute(
            "INSERT INTO segments (timestamp, camera_id, target_detected, "
            "  roi_count, file_size, duration, file_path, object_type, "
            "  avg_sharpness, sharpness_label, object_classes, "
            "  dominant_color, scene_type, time_of_day, "
            "  vehicle_count, person_count, mode, codec, codec_requested, crf) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row[0], row[1], row[2], row[3], enc_size, row[5],
             str(enc_path), row[6], row[7], row[8], row[9],
             row[10], row[11], row[12], row[13], row[14],
             row[15], row[16], row[17], row[18]),
        )
    else:
        # File came from outside the pipeline: minimal row.
        conn.execute(
            "INSERT INTO segments (timestamp, camera_id, target_detected, "
            "  roi_count, file_size, duration, file_path, object_type) "
            "VALUES (datetime('now'), ?, 0, 0, ?, 0, ?, 'unknown')",
            (src_path.stem, enc_size, str(enc_path)),
        )
    conn.commit()


def _record_encrypted_segment(src_path, enc_path):
    """Add a row for the .enc copy; the original row stays.

    If no metadata.db exists yet (a fresh install that has encrypted a clip
    before compressing any), one is created with the full schema, so Metrics
    and the Library count the encrypted clip. Never a bare sqlite file: an empty
    metadata.db makes the storage and search routes fail with "no such table:
    segments". The output folder itself is never created here. A failure is
    logged, never raised: the file was encrypted, so the request still succeeds.
    Author: Bloodawn (KheivenD), 2026-09-24 (cleanup sweep).
    """
    try:
        db_path = _get_db_path()
        if not db_path.exists():
            if not db_path.parent.is_dir():
                raise FileNotFoundError(f"no output folder for the metadata database: {db_path.parent}")
            initialize_database(db_path)
        with get_connection(str(db_path)) as conn:
            _insert_encrypted_row(conn, src_path, enc_path)
    except Exception as e:  # noqa: BLE001
        log.warning("api_encrypt: DB update failed: %s", e)


@encryption_bp.route("/api/encrypt", methods=["POST"])
@password_only
def api_encrypt():
    """Encrypt a plaintext segment to a SIBLING ``Encrypted/`` folder.

    POST body (JSON):
      {
        "file_path": "/absolute/path/to/segment.mp4",
        "password":  "s3cr3t",              // mutually exclusive with key_file
        "key_file":  "/path/to/camera.key"  // mutually exclusive with password
      }

    The original .mp4 is preserved, because encrypting in place meant a
    mistyped password permanently lost the recording. Steps:

      1. Create ``<src_dir>/Encrypted/``  (mkdir -p)
      2. Encrypt to ``<src_dir>/Encrypted/<segment>.mp4.enc``
      3. Leave the original .mp4 untouched
      4. Add a NEW DB row pointing at the .enc (so the metrics table
         shows both the unencrypted clip and its locked copy) instead
         of replacing the original row

    Returns:
      { "enc_path": "...", "size_kb": <int>, "original_kept": True }
    """
    if not _CRYPTO_AVAILABLE:
        return jsonify({"error": "cryptography package not installed. "
                                  "Run: uv sync   (or: pip install cryptography)"}), 503

    req, err = _parse_crypto_request()
    if err:
        return err
    raw_path, password, key_file = req

    # Same trust checks as decrypt: file_path and key_file inside the trusted roots.
    safe_roots = _safe_segment_roots()
    src_path, err = _trusted_path(raw_path, safe_roots, "api_encrypt")
    if err:
        return err
    err = _check_encrypt_source(src_path)
    if err:
        return err
    raw_key, err = _read_key_file(key_file, safe_roots, "api_encrypt")
    if err:
        return err

    target, err = _encrypt_target(src_path, safe_roots)
    if err:
        return err
    target_enc, used_fallback = target
    enc_path, err = _run_encrypt(src_path, password, raw_key, target_enc)
    if err:
        return err

    _record_encrypted_segment(src_path, enc_path)

    size_kb = int(enc_path.stat().st_size / 1024)
    log.info("Encrypted segment: %s -> %s (%d KB)  [original kept]",
             src_path.name, enc_path, size_kb)
    return jsonify({
        "enc_path": str(enc_path),
        "size_kb": size_kb,
        "original_kept": True,
        "original_path": str(src_path),
        # True when the Setup encrypted folder could not be used, so the UI
        # can say where the file actually went.
        "used_fallback": used_fallback,
    })
