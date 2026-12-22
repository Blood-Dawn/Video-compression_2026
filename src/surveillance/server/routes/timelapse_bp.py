"""
src/surveillance/server/routes/timelapse_bp.py

POST /api/timelapse - generate a sped-up summary clip from an already-recorded
segment, so a long, mostly-quiet recording can be reviewed quickly. A
convenience post-process over surveillance.media.timelapse; it never touches the live
pipeline.

Author: Bloodawn (KheivenD), 2026-10-01.
"""
import threading

from flask import Blueprint, jsonify, request

from surveillance.server.logging_setup import log
from surveillance.server.security.path_safety import (allowed_media_roots, claim_unique_path,
                                                     confine_to_allowed)
from surveillance.media.timelapse import make_timelapse, clamp_speed, DEFAULT_SPEED
from surveillance.server.security.auth import password_only

timelapse_bp = Blueprint("timelapse", __name__)

# ffmpeg runs in the request thread for up to ten minutes; one at a time.
_TIMELAPSE_SLOT = threading.Lock()


@timelapse_bp.route("/api/timelapse", methods=["POST"])
@password_only
def api_timelapse():
    """Generate a sped-up timelapse of an existing segment.

    POST body (JSON):
        path  - absolute path to the source segment. Must resolve inside an
                allowed media root (the confinement every file-reading route
                uses) so ffmpeg cannot be run over an arbitrary host path.
        speed - playback speed multiplier, default 8x, clamped to [2, 60].

    Output is written beside the source as "<stem>_timelapse_<speed>x<ext>" and
    is not registered in the compressed index or job history.
    """
    data = request.get_json(force=True) or {}
    raw_path = str(data.get("path", "")).strip()
    if not raw_path:
        return jsonify({"error": "path is required"}), 400

    try:
        src = confine_to_allowed(raw_path, allowed_media_roots())
    except ValueError:
        log.warning("api_timelapse: rejected path outside allowed roots: %s", raw_path)
        return jsonify({"error": "path must be inside an allowed media folder"}), 403

    if not src.is_file():
        return jsonify({"error": f"File not found: {src.name}"}), 400

    speed = clamp_speed(data.get("speed", DEFAULT_SPEED))

    if not _TIMELAPSE_SLOT.acquire(blocking=False):
        return jsonify({"error": "A timelapse is already being made; try again when it finishes."}), 409
    try:
        # A new name each time, so an earlier timelapse is never overwritten.
        out_path = claim_unique_path(src.parent, f"{src.stem}_timelapse_{speed:g}x", src.suffix)
        ok, result = make_timelapse(src, out_path, speed=speed)
    finally:
        _TIMELAPSE_SLOT.release()
    if not ok:
        out_path.unlink(missing_ok=True)
        log.warning("Timelapse failed: %s", result)
        return jsonify({"error": "Timelapse failed, see the server log"}), 500

    log.info("Timelapse generated: %s -> %s (%.0fx)", src.name, out_path.name, speed)
    return jsonify({
        "ok": True,
        "path": str(out_path),
        "filename": out_path.name,
        "speed": speed,
    })
