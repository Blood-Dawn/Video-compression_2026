"""
src/surveillance/server/routes/queries_bp.py

Archive queries: structured segment search, natural-language search,
daily summary and busiest hours.
Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - blueprints).
"""

from flask import Blueprint, jsonify, request

from surveillance.server.logging_setup import log
from surveillance.server.services.gui_state_persist import _load_gui_state
from surveillance.server.services.db_helpers import (_get_archive_db_path, _is_empty_db_error, _rows_to_segment_list,
                                     hourly_detection_counts)
from surveillance.storage.db import (query_by_type, query_daily_storage_summary, query_segments_by_target_count)

queries_bp = Blueprint("queries", __name__)

_QUERY_FAILED = "Query failed, see the server log"
_MAX_LIMIT = 500


def _archive_db():
    """(db_path, None), or (None, 403 response) when archive_dir leaves the media roots."""
    try:
        return _get_archive_db_path(), None
    except ValueError:
        return None, (jsonify({"error": "archive_dir must be inside one of your media folders"}), 403)


def _limit_arg(default: int):
    """(limit, None) clamped to 1..500, or (None, 400 response) for a non-integer."""
    try:
        return max(1, min(int(request.args.get("limit", default)), _MAX_LIMIT)), None
    except (TypeError, ValueError, OverflowError):
        return None, (jsonify({"error": "limit must be an integer"}), 400)


def _limit_arg(default: int) -> int:
    """The ?limit= value clamped to 1..500. A negative LIMIT in SQLite means
    "no limit", so an unclamped value could return the whole table."""
    return max(1, min(int(request.args.get("limit", default)), 500))


@queries_bp.route("/api/query_segments")
def api_query_segments():
    """Filter segments by object_type (and optionally camera_id, time range).

    Query params:
        object_type  - required (e.g. 'vehicle', 'person', 'unknown')
        camera_id    - optional
        start_time   - optional ISO-style timestamp prefix
        end_time     - optional ISO-style timestamp prefix
    """
    object_type = request.args.get("object_type", "").strip()
    if not object_type:
        return jsonify({"error": "object_type is required"}), 400

    db_path, denied = _archive_db()
    if denied:
        return denied
    if not db_path.exists():
        return jsonify({"segments": []})

    try:
        rows = query_by_type(
            object_type=object_type,
            camera_id=request.args.get("camera_id") or None,
            start_time=request.args.get("start_time") or None,
            end_time=request.args.get("end_time") or None,
            db_path=str(db_path),
        )
    except Exception as exc:
        if _is_empty_db_error(exc):
            return jsonify({"segments": []})
        log.exception("Archive query failed")
        return jsonify({"error": _QUERY_FAILED}), 500

    return jsonify({"segments": _rows_to_segment_list(rows, db_path.parent)})


@queries_bp.route("/api/nl_search")
def api_nl_search():
    """Structured natural-language search over segment metadata.

    Query params:
        q      - required phrase, e.g. "red car after 9pm on cam2"
        limit  - optional, default 100, capped at 500
    The parser is deterministic and offline (surveillance.server.services.nl_query); every
    value is SQL-bound, and unrecognized words degrade to a LIKE match. The
    response echoes an "explain" of what was understood so the UI can show it.
    Author: Bloodawn (KheivenD), 2026-08-16 (R5 TASK 5.4).
    """
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"error": "q is required"}), 400

    db_path, denied = _archive_db()
    if denied:
        return denied
    if not db_path.exists():
        return jsonify({"query": q, "explain": {}, "count": 0, "segments": [],
                        })
    from surveillance.server.services.nl_query import search as _nl_search
    limit, bad = _limit_arg(100)
    if bad:
        return bad
    try:
        result = _nl_search(q, str(db_path), limit=limit)
    except Exception:  # noqa: BLE001
        log.exception("Archive query failed")
        return jsonify({"error": _QUERY_FAILED}), 500
    return jsonify(result)


@queries_bp.route("/api/daily_summary")
def api_daily_summary():
    """Return daily storage totals grouped by date and camera."""
    db_path, denied = _archive_db()
    if denied:
        return denied
    if not db_path.exists():
        return jsonify({"rows": []})

    try:
        rows = query_daily_storage_summary(db_path=str(db_path))
    except Exception as exc:
        if _is_empty_db_error(exc):
            return jsonify({"rows": []})
        log.exception("Archive query failed")
        return jsonify({"error": _QUERY_FAILED}), 500

    result = [
        {
            "date": r[0],
            "camera_id": r[1],
            "total_mb": round(r[2] / 1e6, 2),
            "total_hours": r[3],
        }
        for r in rows
    ]
    return jsonify({"rows": result})


@queries_bp.route("/api/busiest")
def api_busiest():
    """Return segments with the highest ROI/detection counts (busiest clips)."""
    db_path, denied = _archive_db()
    if denied:
        return denied
    if not db_path.exists():
        return jsonify({"segments": []})

    limit, bad = _limit_arg(20)
    if bad:
        return bad
    try:
        rows = query_segments_by_target_count(db_path=str(db_path), limit=limit)
    except Exception as exc:
        if _is_empty_db_error(exc):
            return jsonify({"segments": []})
        log.exception("Archive query failed")
        return jsonify({"error": _QUERY_FAILED}), 500

    return jsonify({"segments": _rows_to_segment_list(rows, db_path.parent)})


# Replay the persisted output paths at import so the GUI finds the last
# pipeline and demo segments after a restart.
# Author: Bloodawn (KheivenD), 2026-05-04 (output-dir persistence).
_load_gui_state()


@queries_bp.route("/api/detections_by_hour")
def api_detections_by_hour():
    """Clips with a person and clips with a vehicle, for each hour of the day."""
    db_path, denied = _archive_db()
    if denied:
        return denied
    if not db_path.exists():
        return jsonify({"clips": 0, "hours": hourly_detection_counts(db_path)["hours"],
                        })
    out = hourly_detection_counts(db_path)
    out["db_path"] = str(db_path)
    return jsonify(out)
