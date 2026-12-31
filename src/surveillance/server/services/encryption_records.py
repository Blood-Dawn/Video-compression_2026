"""Recording an encrypted copy in the segment database.

One reason to change: the database schema.
"""

from surveillance.server.logging_setup import log
from surveillance.server.services.db_helpers import _get_db_path
from surveillance.storage.db import get_connection, initialize_database
from surveillance.storage.db.schema import add_missing_columns


def _insert_encrypted_row(conn, src_path, enc_path):
    """Insert the .enc copy's row, cloning the original's metadata when the
    original has one."""
    # Clone the original row's metadata when it exists.
    add_missing_columns(conn)
    row = conn.execute(
        "SELECT timestamp, camera_id, target_detected, roi_count, "
        "       file_size, duration, object_type, "
        "       COALESCE(avg_sharpness, 0), sharpness_label, "
        "       COALESCE(object_classes, '[]'), dominant_color, "
        "       COALESCE(scene_type, 'unknown'), time_of_day, "
        "       COALESCE(vehicle_count, 0), COALESCE(person_count, 0), "
        "       mode, codec, codec_requested, crf "
        "FROM segments WHERE file_path = ?",
        (str(src_path),),
    ).fetchone()
    enc_size = enc_path.stat().st_size
    if row:
        conn.execute(
            "INSERT INTO segments (timestamp, camera_id, target_detected, "
            "  roi_count, file_size, duration, file_path, object_type, "
            "  avg_sharpness, sharpness_label, object_classes, "
            "  dominant_color, scene_type, time_of_day, "
            "  vehicle_count, person_count, mode, codec, codec_requested, crf) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row[0], row[1], row[2], row[3], enc_size, row[5],
             str(enc_path), row[6], row[7], row[8], row[9],
             row[10], row[11], row[12], row[13], row[14],
             row[15], row[16], row[17], row[18]),
        )
    else:
        # File came from outside the pipeline: minimal row.
        conn.execute(
            "INSERT INTO segments (timestamp, camera_id, target_detected, "
            "  roi_count, file_size, duration, file_path, object_type) "
            "VALUES (datetime('now'), ?, 0, 0, ?, 0, ?, 'unknown')",
            (src_path.stem, enc_size, str(enc_path)),
        )
    conn.commit()


def _record_encrypted_segment(src_path, enc_path):
    """Add a row for the .enc copy; the original row stays.

    If no metadata.db exists yet (a fresh install that has encrypted a clip
    before compressing any), one is created with the full schema, so Metrics
    and the Library count the encrypted clip. Never a bare sqlite file: an empty
    metadata.db makes the storage and search routes fail with "no such table:
    segments". The output folder itself is never created here. A failure is
    logged, never raised: the file was encrypted, so the request still succeeds.
    Author: Bloodawn (KheivenD), 2026-09-24 (cleanup sweep).
    """
    try:
        db_path = _get_db_path()
        if not db_path.exists():
            if not db_path.parent.is_dir():
                raise FileNotFoundError(f"no output folder for the metadata database: {db_path.parent}")
            initialize_database(db_path)
        with get_connection(str(db_path)) as conn:
            _insert_encrypted_row(conn, src_path, enc_path)
    except Exception as e:  # noqa: BLE001
        log.warning("api_encrypt: DB update failed: %s", e)
