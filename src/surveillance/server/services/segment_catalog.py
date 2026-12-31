"""Data access for recorded segments across the metadata databases.

One reason to change: where segments are stored or how they are queried.
"""

import sqlite3
from pathlib import Path

from surveillance.server.state import _state_lock, _status, _demo_lock, _demo_state
from surveillance.storage.db.schema import add_missing_columns
from surveillance.storage.db import get_connection


# Repo root (.../src/surveillance/server/routes/<bp>_bp.py -> parents[4]).
_ROOT = Path(__file__).resolve().parents[4]


def _segment_absolute_path(file_path: str, output_dir: str) -> Path:
    """Resolve a segment path from DB into an absolute path."""
    p = Path(file_path)
    if not p.is_absolute():
        p = Path(output_dir) / p
    return p.resolve()


def _candidate_roots() -> list[Path]:
    """Every folder that may hold a metadata.db, resolved, de-duplicated.

    The pipeline writes <output_dir>/metadata.db. Demo runs write under the
    demo's last output root, which can legitimately differ (./outputs vs
    OneDrive/SVCS), and demo recordings went missing from the metrics tab
    when only the pipeline root was walked. ./outputs is the fallback for a
    fresh clone.
    Author: Bloodawn (KheivenD), 2026-05-04 (demo-output discovery).
    """
    with _state_lock:
        cfg = _status.get("config", {})
    with _demo_lock:
        demo_last_root = _demo_state.get("last_output_root", "")

    roots: list[Path] = []
    for raw in (cfg.get("output_dir", ""), demo_last_root, str(_ROOT / "outputs")):
        if not raw:
            continue
        try:
            p = Path(raw).resolve()
        except (OSError, ValueError, RuntimeError, TypeError):
            continue
        if p not in roots:
            roots.append(p)
    return roots


def _metadata_dbs(roots: list[Path]) -> list[Path]:
    """Every metadata.db under the existing roots, each once, sorted.

    A root nested inside another root is not walked a second time: the outer
    rglob already reaches it, and the walk is the expensive part.
    """
    existing = [r for r in roots if r.exists()]
    outermost = [r for r in existing
                 if not any(o != r and o in r.parents for o in existing)]
    found: set[Path] = set()
    for root in outermost:
        for db in root.rglob("metadata.db"):
            found.add(db.resolve())
    return sorted(found)


def _ensure_hidden_column(conn) -> None:
    """Add segments.hidden to a database created before the column existed."""
    cols = {c[1] for c in conn.execute("PRAGMA table_info(segments)").fetchall()}
    if "hidden" not in cols:
        conn.execute("ALTER TABLE segments ADD COLUMN hidden INTEGER DEFAULT 0")


def _segment_filters(args):
    """WHERE fragments, bound params and row limit for /api/segments.

    ``args`` is the request's query mapping. Every fragment is a literal; user
    values only ever reach the database as bound parameters. The limit is 500
    when any filter is set, else 200.
    """
    # Same WHERE clause and params for every db.
    filters: list[str] = ["COALESCE(hidden, 0) = 0"]
    params:  list      = []

    f_type      = args.get("object_type", "").strip()
    f_color     = args.get("color", "").strip()
    f_scene     = args.get("scene_type", "").strip()
    f_tod       = args.get("time_of_day", "").strip()
    f_cam       = args.get("camera_id", "").strip()
    f_start     = args.get("start_time", "").strip()
    f_end       = args.get("end_time", "").strip()
    f_min_rois  = args.get("min_roi_count", "").strip()
    f_enc_only  = args.get("encrypted_only", "").strip() == "1"
    # Persons whose bbox was also confirmed by YOLO pose keypoints
    # (surveillance/engine/detection/pose_onnx_backend.py), not just the bbox classifier.
    f_pose_only = args.get("pose_verified_only", "").strip() == "1"

    if f_type:
        if f_type in ("person", "vehicle", "animal"):
            # A single-class pick must also match combo labels such as
            # "person+vehicle", or mixed-type segments vanish from the
            # filter. An explicit combo pick falls to the exact match below.
            filters.append(
                "(COALESCE(object_type,'unknown') = ?"
                " OR COALESCE(object_type,'unknown') LIKE ?"
                " OR COALESCE(object_type,'unknown') LIKE ?)"
            )
            params.extend([f_type, f"{f_type}+%", f"%+{f_type}"])
        else:
            filters.append("COALESCE(object_type,'unknown') = ?")
            params.append(f_type)
    for clause, value in (
        ("dominant_color = ?", f_color),
        ("COALESCE(scene_type,'unknown') = ?", f_scene),
        ("time_of_day = ?", f_tod),
        ("camera_id = ?", f_cam),
        ("timestamp >= ?", f_start),
        ("timestamp <= ?", f_end),
    ):
        if value:
            filters.append(clause)
            params.append(value)
    if f_min_rois:
        try:
            params.append(int(f_min_rois))
            filters.append("roi_count >= ?")
        except ValueError:
            pass
    if f_enc_only:
        filters.append("file_path LIKE ?")
        params.append("%.enc")
    if f_pose_only:
        filters.append("COALESCE(pose_verified_person_count, 0) > 0")

    has_filters = any([f_type, f_color, f_scene, f_tod, f_cam, f_start, f_end, f_min_rois, f_enc_only, f_pose_only])
    row_limit   = 500 if has_filters else 200
    return filters, params, row_limit


def _query_segment_rows(all_dbs, filters, params, row_limit):
    """Run the segment query on every metadata db and merge newest first.

    Returns a list of (row, db_folder) capped at ``row_limit``. A corrupt or
    schema-mismatched db is skipped.
    """
    where = " AND ".join(filters)
    query = f"""
        SELECT timestamp, camera_id, target_detected, roi_count,
               file_size, duration, file_path,
               COALESCE(object_type, 'unknown')  AS object_type,
               avg_sharpness, sharpness_label,
               COALESCE(object_classes, '[]')    AS object_classes,
               dominant_color,
               COALESCE(scene_type, 'unknown')   AS scene_type,
               time_of_day,
               COALESCE(vehicle_count, 0)        AS vehicle_count,
               COALESCE(person_count, 0)         AS person_count,
               COALESCE(pose_verified_person_count, 0) AS pose_verified_person_count,
               mode, codec, codec_requested, crf
        FROM segments
        WHERE {where}
        ORDER BY timestamp DESC
        LIMIT {row_limit}
    """

    # Query every db, tagging each row with its db folder so relative file
    # paths resolve, then merge and re-sort.
    all_rows: list[tuple] = []
    for db_path in all_dbs:
        db_dir = str(db_path.parent)
        try:
            with get_connection(str(db_path)) as conn:
                # A db from an older version lacks the newer columns until a
                # run touches it; without this its clips would vanish here.
                add_missing_columns(conn)
                rows = conn.execute(query, params).fetchall()
        except sqlite3.Error:
            continue  # corrupt or schema-mismatched db
        all_rows.extend((r, db_dir) for r in rows)

    all_rows.sort(key=lambda x: x[0][0], reverse=True)
    all_rows = all_rows[:row_limit]
    return all_rows
