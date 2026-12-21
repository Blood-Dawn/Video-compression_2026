"""
surveillance.storage.db  -  SQLite metadata index for encoded video segments.

This package used to be a single 333-line ``utils/db.py``. The 2026-05-14
audit flagged it as a code-smell because schema definition and query
helpers had no clean boundary, making it hard to reason about which
functions ran DDL vs. plain reads. The split is purely structural - no
behavior change.

Layout::

    surveillance/storage/db/
        __init__.py    ← re-exports the public surface (this file)
        schema.py      ← get_connection() + initialize_database() + DDL
        queries.py     ← insert_segment() + query_* helpers

Every prior caller still imports the same names: ``from surveillance.storage.db import
insert_segment`` works exactly as before, because they're re-exported
here. New code can pick the narrower import if it wants to make intent
visible::

    from surveillance.storage.db.schema import initialize_database
    from surveillance.storage.db.queries import insert_segment, query_recent_targets

Design notes (preserved from the original module):
  - All functions accept an explicit ``db_path`` argument so tests can
    use in-memory or tmp databases without touching the real metadata.db.
  - WAL journal mode is enabled on every connection for concurrent-read
    safety (multiple cameras, query tools running alongside the pipeline).
  - An index on (camera_id, timestamp) makes query_recent_targets
    O(log n) instead of O(n) as the table grows with weeks of footage.

Author: Bloodawn (KheivenD), 2026-05-14 (audit split).
"""

from __future__ import annotations


# DB_NAME and SegmentRow live in ``models`` so that schema and queries can
# import them without importing this package back (an import cycle).
from surveillance.storage.db.models import DB_NAME, SegmentRow  # noqa: E402,F401


# ── Public re-exports ─────────────────────────────────────────────────────
from surveillance.storage.db.schema import get_connection, initialize_database  # noqa: E402
from surveillance.storage.db.queries import (  # noqa: E402
    insert_segment,
    query_recent_targets,
    query_segments_by_target_count,
    query_daily_storage_summary,
    query_by_type,
)

__all__ = [
    "DB_NAME",
    "SegmentRow",
    "get_connection",
    "initialize_database",
    "insert_segment",
    "query_recent_targets",
    "query_segments_by_target_count",
    "query_daily_storage_summary",
    "query_by_type",
]
