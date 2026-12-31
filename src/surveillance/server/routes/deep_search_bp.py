"""
Deep search: scan a chosen video again and look for a particular car or person.

Searching is read-only. Downloading models, scanning and removing a scan use
the network, CPU or stored data, so they need the dashboard password rather
than a device token.
"""
from flask import Blueprint, Response, current_app, jsonify, request

from surveillance.engine.search import colors, model_files
from surveillance.server.edition import is_field
from surveillance.server.logging_setup import log
from surveillance.server.security.auth import refuse_device_token
from surveillance.server.services import auto_index, deep_search
from surveillance.server.services.db_helpers import _get_archive_db_path
from surveillance.storage.db import deep_objects

deep_search_bp = Blueprint("deep_search", __name__)

_PASSWORD_ONLY = "Deep search scans require the dashboard password, not a device token."


def _db():
    """The metadata.db to use, or None when the output folder cannot be used."""
    try:
        return _get_archive_db_path()
    except ValueError:
        return None


def _seconds(name: str) -> float | None:
    """"90" or "1:30" as seconds; ValueError for anything else."""
    text = request.args.get(name, "").strip()
    if not text:
        return None
    total = 0.0
    for part in text.split(":"):
        total = total * 60 + float(part)
    return total


def _asked() -> dict:
    """The search parameters of this request. ValueError names a bad one."""
    args = request.args
    asked = {"q": args.get("q", "").strip()[:200], "kind": args.get("kind", ""),
             "movement": args.get("movement", ""), "plate": args.get("plate", "").strip()[:12],
             "from_s": _seconds("from"), "to_s": _seconds("to"),
             "video_id": args.get("video", type=int), "like": args.get("like", type=int),
             "weak": args.get("weak") == "1",
             "colors": {p: args[p] for p in deep_search.COLOR_PARTS if args.get(p)}}
    if asked["kind"] and asked["kind"] not in deep_search.KINDS:
        raise ValueError("unknown kind")
    if asked["movement"] not in ("", "moving", "still"):
        raise ValueError("unknown movement")
    if any(value not in colors.NAMES for value in asked["colors"].values()):
        raise ValueError("unknown color")
    return asked


@deep_search_bp.route("/api/deep_search")
def api_deep_search():
    try:
        asked = _asked()
    except ValueError:
        return jsonify({"error": "One of the search values is not valid"}), 400
    db_path = _db()
    if db_path is None or not db_path.exists():
        return jsonify({"total": 0, "ranked": False, "results": []})
    if asked["q"] and not model_files.installed():
        return jsonify({"error": "Deep search is not set up yet"}), 409
    try:
        return jsonify(deep_search.search(db_path, asked))
    except Exception:  # noqa: BLE001
        log.exception("Deep search failed")
        return jsonify({"error": "Search failed, see the server log"}), 500


@deep_search_bp.route("/api/deep_search/status")
def api_deep_status():
    return jsonify({**deep_search.status(_db()), "auto": auto_index.status()})


@deep_search_bp.route("/api/deep_search/setup", methods=["POST"])
def api_deep_setup():
    """Download the models. The only step here that uses the network."""
    refused = refuse_device_token(_PASSWORD_ONLY)
    if refused:
        return refused
    if is_field(current_app.config.get("SVCS_RESOLVED_EDITION")):
        return jsonify({"error": "The offline field edition does not download models. "
                                 f"Copy the files into {model_files.model_dir()}"}), 403
    started = deep_search.start_download()
    return jsonify({"started": started}), 202 if started else 409


@deep_search_bp.route("/api/deep_search/auto", methods=["POST"])
def api_deep_auto():
    """{"enabled": bool}: index new recordings by themselves."""
    refused = refuse_device_token(_PASSWORD_ONLY)
    if refused:
        return refused
    enabled = (request.get_json(silent=True) or {}).get("enabled")
    if not isinstance(enabled, bool):
        return jsonify({"error": "enabled must be true or false"}), 400
    if auto_index.forced() is not None:
        return jsonify({"error": "SVCS_AUTO_INDEX decides this on this computer"}), 409
    auto_index.set_enabled(enabled)
    return jsonify({"ok": True})


@deep_search_bp.route("/api/deep_search/scan", methods=["POST"])
def api_deep_scan():
    """{"path": video}. The video must be in a folder the app already uses."""
    refused = refuse_device_token(_PASSWORD_ONLY)
    if refused:
        return refused
    if not deep_search.installed():
        return jsonify({"error": "Deep search is not set up yet"}), 409
    body = request.get_json(silent=True) or {}
    path = deep_search.resolve_video(str(body.get("path", "")).strip())
    if path is None:
        return jsonify({"error": "Pick a video from your library, or upload it first"}), 400
    db_path = _db()
    if db_path is None:
        return jsonify({"error": "The output folder cannot be used"}), 409
    db_path.parent.mkdir(parents=True, exist_ok=True)
    started = deep_search.start_scan(db_path, path)
    if not started:
        return jsonify({"started": False, "error": "Another scan is still running"}), 409
    return jsonify({"started": True}), 202


@deep_search_bp.route("/api/deep_search/cancel", methods=["POST"])
def api_deep_cancel():
    refused = refuse_device_token(_PASSWORD_ONLY)
    if refused:
        return refused
    deep_search.cancel()
    return jsonify({"ok": True})


@deep_search_bp.route("/api/deep_search/forget", methods=["POST"])
def api_deep_forget():
    """{"video": id}: remove one scan. The video file is not touched."""
    refused = refuse_device_token(_PASSWORD_ONLY)
    if refused:
        return refused
    video_id = (request.get_json(silent=True) or {}).get("video")
    db_path = _db()
    if not isinstance(video_id, int) or db_path is None or not db_path.exists():
        return jsonify({"error": "not found"}), 404
    deep_objects.ensure_tables(db_path)
    deep_objects.forget(db_path, video_id)
    return jsonify({"ok": True})


@deep_search_bp.route("/api/deep_search/thumb")
def api_deep_thumb():
    """The stored picture of one appearance (?id=)."""
    db_path = _db()
    object_id = request.args.get("id", type=int)
    if db_path is None or not db_path.exists() or object_id is None:
        return jsonify({"error": "not found"}), 404
    deep_objects.ensure_tables(db_path)
    found = deep_objects.thumb(db_path, object_id)
    if found is None or deep_search.resolve_video(found[0]) is None:
        return jsonify({"error": "not found"}), 404
    return Response(found[1], mimetype="image/jpeg",
                    headers={"Cache-Control": "private, no-cache"})
