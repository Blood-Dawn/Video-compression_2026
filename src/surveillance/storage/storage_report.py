"""
Totals over the segment index.

One reason to change: the segments table or the report's fields.
"""

from surveillance.storage.db import get_connection


def storage_report(db_path) -> dict:
    """Aggregate statistics from the metadata index."""
    with get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            SELECT
                COUNT(*)                 AS total_segments,
                COALESCE(SUM(file_size), 0)   AS total_bytes,
                COALESCE(SUM(target_detected), 0) AS segments_with_targets,
                COALESCE(SUM(roi_count), 0)   AS total_roi_detections,
                COALESCE(SUM(duration),  0.0) AS total_duration_s
            FROM segments
            """
        )
        row = cursor.fetchone()

    return {
        "total_segments":       row[0],
        "total_bytes":          row[1],
        "total_gb":             round(row[1] / 1e9, 3),
        "segments_with_targets": row[2],
        "total_roi_detections": row[3],
        "total_duration_hours": round(row[4] / 3600, 2),
    }
