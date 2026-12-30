"""
Video analysis for the Metrics page: start a run, follow it, export it.
Author: Bloodawn (KheivenD), 2026-12-30 (advanced metrics).
"""

import csv
import io
import json
from pathlib import Path

from flask import Blueprint, Response, jsonify, request

from surveillance.server.security.auth import password_only
from surveillance.server.security.path_safety import allowed_media_roots, is_path_allowed
from surveillance.server.services import analysis_jobs
from surveillance.media.video_formats import ALL_INGEST_EXTS

analysis_bp = Blueprint("analysis", __name__)


def _video_file(raw) -> Path:
    """A video inside the folders SVCS already manages, else ValueError."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Choose a video first.")
    path = Path(raw.strip()).expanduser()
    if path.suffix.lower() == ".enc":
        raise ValueError("This clip is encrypted. Decrypt it first, then analyze the copy.")
    if not is_path_allowed(path, allowed_media_roots()):
        raise ValueError("That file is outside your SVCS folders. Add its folder in the Library.")
    path = path.resolve()
    if path.suffix.lower() not in ALL_INGEST_EXTS or not path.is_file():
        raise ValueError("That is not a video file SVCS can find.")
    return path


@analysis_bp.route("/api/analysis/start", methods=["POST"])
@password_only
def api_analysis_start():
    body = request.get_json(silent=True) or {}
    try:
        path = _video_file(body.get("path"))
        source = None
        if body.get("compare", True):
            chosen = str(body.get("source") or "").strip()
            source = _video_file(chosen) if chosen else analysis_jobs.find_source(path)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    job, accepted = analysis_jobs.start(path, source)
    if not accepted:
        return jsonify({"error": f"Still analyzing {job.get('file_name')}. One video at a time."}), 409
    return jsonify(job)


@analysis_bp.route("/api/analysis/<job_id>")
def api_analysis_status(job_id):
    job = analysis_jobs.status(job_id)
    if job is None:
        return jsonify({"error": "No such analysis."}), 404
    if job["state"] == "done":
        result = analysis_jobs.load(job_id)
        result.pop("frame_table", None)
        job["report"] = result
    return jsonify(job)


@analysis_bp.route("/api/analysis/<job_id>/export.<kind>")
def api_analysis_export(job_id, kind):
    result = analysis_jobs.load(job_id)
    if result is None or kind not in ("csv", "json"):
        return jsonify({"error": "No such analysis."}), 404
    stem = Path(result["stream"]["file_name"]).stem
    name = "".join(c if c.isalnum() or c in "-_" else "_" for c in stem) or "video"
    if kind == "json":
        body, mime = json.dumps(result, indent=1), "application/json"
    else:
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(result["frame_table"]["columns"])
        writer.writerows(result["frame_table"]["rows"])
        body, mime = out.getvalue(), "text/csv"
    return Response(body, mimetype=mime, headers={
        "Content-Disposition": f'attachment; filename="{name}-analysis.{kind}"'})
