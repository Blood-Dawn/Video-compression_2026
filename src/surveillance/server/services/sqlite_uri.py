"""
src/surveillance/server/services/sqlite_uri.py

A read-only sqlite3 URI for a database path. The path is percent-encoded, so a
folder called "Cam #1" or "100%" opens the right file instead of a shorter one.
"""

from pathlib import Path


def readonly_uri(db_path) -> str:
    return Path(db_path).resolve().as_uri() + "?mode=ro"
