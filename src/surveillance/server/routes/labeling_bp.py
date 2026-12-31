"""
Labeling: fix the boxes on a video by hand, then export them.

Reading is open to any signed-in caller. Saving and exporting write to disk,
so they need the dashboard password rather than a device token.
"""
from flask import Blueprint, Response, jsonify, request

from surveillance.server.logging_setup import log
from surveillance.server.security.auth import password_only
from surveillance.server.services import deep_search, labeling
from surveillance.server.services.db_helpers import _get_archive_db_path, _output_dir

labeling_bp = Blueprint("labeling", __name__)

_PASSWORD_ONLY = "Saving and exporting labels require the dashboard password, not a device token."
_NOT_FOUND = "Pick a video from your library, or upload it first"


def _video(raw):
    """(path, None), or (None, 400 response) for anything outside the media folders."""
    path = deep_search.resolve_video(str(raw or "").strip())
    if path is None:
        return None, (jsonify({"error": _NOT_FOUND}), 400)
    return path, None


def _db():
    db_path = _get_archive_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return db_path


def _answer(work):
    """Run ``work``; a ValueError is the caller's to read, anything else is logged."""
    try:
        return work()
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:  # noqa: BLE001
        log.exception("Labeling failed")
        return jsonify({"error": "Labeling failed, see the server log"}), 500


@labeling_bp.route("/api/labels")
def api_labels():
    """?path= video. ?fresh=1 starts again from the Deep search scan."""
    path, refused = _video(request.args.get("path"))
    if refused:
        return refused
    fresh = request.args.get("fresh") == "1"
    return _answer(lambda: jsonify(labeling.load(_db(), path, fresh)))


@labeling_bp.route("/api/labels/frame")
def api_label_frame():
    """The picture at ?t= seconds of ?path=."""
    path, refused = _video(request.args.get("path"))
    if refused:
        return refused
    seconds = request.args.get("t", default=0.0, type=float)
    return _answer(lambda: Response(labeling.frame_jpeg(path, seconds), mimetype="image/jpeg",
                                    headers={"Cache-Control": "private, max-age=60"}))


@labeling_bp.route("/api/labels", methods=["POST"])
@password_only(message=_PASSWORD_ONLY)
def api_labels_save():
    """{"path": video, "tracks": [...]}"""
    body = request.get_json(silent=True) or {}
    path, refused = _video(body.get("path"))
    if refused:
        return refused
    return _answer(lambda: jsonify({"saved": labeling.save(_db(), path, body.get("tracks"))}))


@labeling_bp.route("/api/labels/export", methods=["POST"])
@password_only(message=_PASSWORD_ONLY)
def api_labels_export():
    """{"path": video, "include_video": bool, "password": str}. Writes a file, sends none."""
    body = request.get_json(silent=True) or {}
    path, refused = _video(body.get("path"))
    if refused:
        return refused

    def work():
        written = labeling.export_bundle(_db(), path, _output_dir(),
                                         body.get("include_video") is True,
                                         str(body.get("password") or ""))
        return jsonify({"file": str(written)})

    return _answer(work)
