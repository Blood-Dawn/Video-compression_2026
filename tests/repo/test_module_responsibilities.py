"""Guards for the single responsibility split.

Old import paths must keep working, and the modules that hold rules or data
access must not depend on Flask (presentation stays in the route modules).
"""

import ast
import importlib
from pathlib import Path

import numpy as np
import pytest

SRC = Path(__file__).resolve().parents[2] / "src"

#: old module -> {new module: names that moved and must still import from the old one}
MOVED = {
    "surveillance.engine.compression.roi_encoder": {
        "surveillance.engine.compression.roi_overlays":
            ["draw_corner_overlay", "draw_labeled_boxes"],
        "surveillance.engine.compression.ffmpeg_support":
            ["_ffmpeg_encoder_usable", "_ffmpeg_pipe_process"],
    },
    "surveillance.engine.enhancement.plate_reader": {
        "surveillance.engine.enhancement.plate_backends": ["_select_backend"],
    },
    "surveillance.engine.enhancement.enhancer": {
        "surveillance.engine.enhancement.gpu_detect": ["detect_gpu", "best_device"],
    },
    "surveillance.events.push_notify": {
        "surveillance.events.outbound_url":
            ["check_outbound_url", "pin_resolution", "validate_push_url"],
        "surveillance.events.push_config": ["load_config", "save_config", "public_config"],
        "surveillance.events.push_messages": ["strip_paths"],
    },
    "surveillance.server.routes.library_bp": {
        "surveillance.server.services.library_paths": ["_safe_video", "VIDEO_EXTS"],
        "surveillance.server.services.library_listing": ["_cached_listing"],
    },
    "surveillance.server.routes.files_bp": {
        "surveillance.server.services.upload_storage": ["_upload_dir"],
        "surveillance.server.services.segment_catalog": ["_query_segment_rows"],
    },
}

#: Rules and data access. None of these may import Flask.
NO_FLASK = [
    "engine/compression/codec_args.py",
    "engine/compression/scene_activity.py",
    "engine/compression/segment_audio.py",
    "engine/compression/segment_encryption.py",
    "events/outbound_url.py",
    "events/push_config.py",
    "events/push_messages.py",
    "server/services/encryption_records.py",
    "server/services/library_listing.py",
    "server/services/library_paths.py",
    "server/services/library_thumbnails.py",
    "server/services/library_trash.py",
    "server/services/segment_catalog.py",
    "server/services/segment_json.py",
    "server/services/upload_storage.py",
    "storage/storage_report.py",
]


@pytest.mark.parametrize("old", sorted(MOVED))
def test_old_import_paths_still_work(old):
    old_module = importlib.import_module(old)
    for new, names in MOVED[old].items():
        new_module = importlib.import_module(new)
        for name in names:
            assert getattr(old_module, name) is getattr(new_module, name), name


@pytest.mark.parametrize("relative", NO_FLASK)
def test_logic_modules_do_not_depend_on_flask(relative):
    tree = ast.parse((SRC / "surveillance" / relative).read_text(encoding="utf-8"))
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    assert not [m for m in imported if m.split(".")[0] == "flask"]


def test_codec_arguments_are_a_pure_function():
    from surveillance.engine.compression.codec_args import output_kwargs

    kw = output_kwargs(23, 25.0, codec="libx264", gop_seconds=4,
                       max_bitrate_kbps=2000, preset="medium")
    assert kw == {"vcodec": "libx264", "pix_fmt": "yuv420p", "crf": 23,
                  "preset": "medium", "g": 100,
                  "maxrate": "2000k", "bufsize": "4000k"}


def test_scene_activity_marks_cells_and_lists_quiet_ones():
    from surveillance.engine.compression import scene_activity

    grid = np.zeros((9, 16), dtype=float)
    score = scene_activity.mark_activity(grid, [(0, 0, 100, 100)], 1600, 900, 0.0)
    assert grid[0, 0] == 1.0 and grid[8, 15] == 0.0
    assert score > 0.0
    assert scene_activity.roi_filters(grid, 1, 0.4, 1600, 900) == []
    assert scene_activity.roi_filters(grid, 2, 0.4, 1600, 900)


def test_encryption_without_a_password_or_key_keeps_the_plaintext(tmp_path):
    from surveillance.engine.compression import segment_encryption

    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video")
    assert segment_encryption.encrypt_segment(clip, None, None) is None
    assert clip.read_bytes() == b"video"


def test_storage_report_on_an_empty_index(tmp_path):
    from surveillance.storage.db import initialize_database
    from surveillance.storage.storage_report import storage_report

    db = tmp_path / "metadata.db"
    initialize_database(str(db))
    report = storage_report(str(db))
    assert report["total_segments"] == 0 and report["total_bytes"] == 0
