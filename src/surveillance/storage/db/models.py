"""
surveillance.storage.db.models  -  Constants and types shared by the db modules.
"""

from __future__ import annotations

# ── Shared constants ──────────────────────────────────────────────────────
# Default database filename. Override via the db_path argument on every
# function so callers are always explicit. This constant exists only for
# backward compatibility; new code should pass db_path explicitly.
DB_NAME = "metadata.db"

# Type alias for a row returned from the segments table.
# (id, timestamp, camera_id, target_detected, roi_count, file_size,
#  duration, file_path, object_type) + the v2 enhanced-metadata columns
# are appended on the right; we keep the alias narrow for callers that
# only consume the legacy columns.
SegmentRow = tuple[int, str, str, int, int, int, float, str, str]
