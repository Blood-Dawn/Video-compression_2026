"""
Search by what footage looks like, with a local CLIP model.

Searching is read-only. Downloading the model and building the index take
disk, CPU and (for the download) the network, so they need the dashboard
password rather than a device token.
"""
import subprocess

import cv2
import numpy as np
from flask import Blueprint, Response, current_app, jsonify, request

from surveillance.engine.search import model_files, still_scene
from surveillance.media.ffmpeg import LOCAL_INPUT_PROTOCOLS, ffmpeg_path
from surveillance.server.edition import is_field
from surveillance.server.logging_setup import log
from surveillance.server.security.auth import refuse_device_token
from surveillance.server.services import visual_search
from surveillance.server.services.db_helpers import _get_archive_db_path
from surveillance.storage.db import vectors

visual_search_bp = Blueprint("visual_search", __name__)

_PASSWORD_ONLY = "Setting up visual search requires the dashboard password, not a device token."
_NOT_SET_UP = "Visual search is not set up yet"
_MAX_PICTURE_BYTES = 20 * 1024 * 1024


def _archive_db():
    """The metadata.db to use, or None when there is nothing recorded."""
    try:
        path = _get_archive_db_path()
    except ValueError:
        return None
    return path if path.exists() else None


@visual_search_bp.route("/api/visual_search")
def api_visual_search():
    """?q= phrase, ?limit= (default 24, at most 100)."""
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"error": "q is required"}), 400
    try:
        limit = int(request.args.get("limit", 24))
    except ValueError:
        return jsonify({"error": "limit must be a whole number"}), 400
    if not model_files.installed():
        return jsonify({"error": _NOT_SET_UP}), 409
    db_path = _archive_db()
    if db_path is None:
        return jsonify({"query": q, "explain": {}, "count": 0, "segments": []})
    try:
        return jsonify(visual_search.search(q, db_path, visual_search.get_model(), limit))
    except Exception:  # noqa: BLE001
        log.exception("Visual search failed")
        return jsonify({"error": "Search failed, see the server log"}), 500


@visual_search_bp.route("/api/visual_search/image", methods=["POST"])
def api_visual_image():
    """A "picture" file: find the clips that show something like it. The
    picture is read in memory and not kept."""
    upload = request.files.get("picture")
    data = upload.read(_MAX_PICTURE_BYTES + 1) if upload else b""
    if len(data) > _MAX_PICTURE_BYTES:
        return jsonify({"error": "That picture is over 20 MB"}), 413
    try:
        picture = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
    except cv2.error:
        picture = None
    if picture is None:
        return jsonify({"error": "Choose a JPG, PNG, BMP or WebP picture"}), 400
    if not model_files.installed():
        return jsonify({"error": _NOT_SET_UP}), 409
    db_path = _archive_db()
    if db_path is None:
        return jsonify({"count": 0, "segments": []})
    try:
        return jsonify(visual_search.search_picture(picture, db_path, visual_search.get_model()))
    except Exception:  # noqa: BLE001
        log.exception("Picture search failed")
        return jsonify({"error": "Search failed, see the server log"}), 500


@visual_search_bp.route("/api/visual_search/status")
def api_visual_status():
    return jsonify(visual_search.status(_archive_db()))


@visual_search_bp.route("/api/visual_search/setup", methods=["POST"])
def api_visual_setup():
    """Download the model. The only step here that uses the network."""
    refused = refuse_device_token(_PASSWORD_ONLY)
    if refused:
        return refused
    if is_field(current_app.config.get("SVCS_RESOLVED_EDITION")):
        return jsonify({"error": "The offline field edition does not download models. "
                                 f"Copy the files into {model_files.model_dir()}"}), 403
    started = visual_search.start_download()
    return jsonify({"started": started}), 202 if started else 409


@visual_search_bp.route("/api/visual_search/index", methods=["POST"])
def api_visual_index():
    refused = refuse_device_token(_PASSWORD_ONLY)
    if refused:
        return refused
    if not model_files.installed():
        return jsonify({"error": _NOT_SET_UP}), 409
    db_path = _archive_db()
    if db_path is None:
        return jsonify({"started": False, "error": "Nothing has been recorded yet"}), 409
    started = visual_search.start_index(db_path)
    return jsonify({"started": started}), 202 if started else 409


def _thumb_filter(box) -> str:
    """Scale to 320 wide, outlining ``box`` (left, top, width, height as fractions)."""
    if not box:
        return "scale=320:-2"
    left, top, width, height = (float(v) for v in box)
    return (f"scale=320:-2,drawbox=x=iw*{left:.4f}:y=ih*{top:.4f}"
            f":w=iw*{width:.4f}:h=ih*{height:.4f}:color=yellow@0.9:t=2")


@visual_search_bp.route("/api/visual_search/thumb")
def api_visual_thumb():
    """A small JPEG of the moment behind a search result (?id=moment_id), with
    the part of the frame that matched outlined."""
    db_path = _archive_db()
    vector_id = request.args.get("id", type=int)
    if db_path is None or vector_id is None:
        return jsonify({"error": "not found"}), 404
    vectors.ensure_tables(db_path)
    found = vectors.moment(db_path, vector_id)
    path = visual_search.resolve_clip(db_path, found[0]) if found else None
    if path is None:
        return jsonify({"error": "not found"}), 404
    seek = ["-ss", f"{found[1]:.2f}"]
    if found[1] < 0:        # found in the still picture, which the video may not show
        path, seek = still_scene.sidecar_path(path), []     # seeking a picture gives nothing
    cmd = [ffmpeg_path(), "-v", "error", "-nostdin", *seek,
           *LOCAL_INPUT_PROTOCOLS, "-i", str(path), "-frames:v", "1",
           "-vf", _thumb_filter(found[2]), "-f", "image2pipe", "-c:v", "mjpeg", "-"]
    try:
        jpeg = subprocess.run(cmd, check=True, capture_output=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        jpeg = b""
    if not jpeg:
        return jsonify({"error": "not found"}), 404
    return Response(jpeg, mimetype="image/jpeg",
                    headers={"Cache-Control": "private, max-age=3600"})
