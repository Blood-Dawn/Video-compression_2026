"""Correctness fixes from the S11 to S14 reviews of the dashboard.

S11-013: "after 9pm" and "today" in search mean the viewer's local clock.
S12 / S13 / S14: the JS fixes, run as a node suite (tests/js/web_ui_fixes.test.js).
S13-038: the native folder picker says when it could not show a dialog.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import surveillance.server.app as gui_module  # noqa: E402
from surveillance.server import native_dialog  # noqa: E402
from surveillance.server.services.nl_query import search  # noqa: E402
from surveillance.storage.db import get_connection, initialize_database  # noqa: E402


# S12 / S13 / S14 (JS) --------------------------------------------------------

@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_node_suite_passes():
    proc = subprocess.run(
        ["node", "--test", str(ROOT / "tests" / "js" / "web_ui_fixes.test.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]


def test_retention_panel_has_a_status_line():
    html = (SRC / "surveillance" / "server" / "web" / "templates" / "index.html").read_text(encoding="utf-8")
    assert 'id="ret-save-status"' in html


# S11-013 -------------------------------------------------------------------

@pytest.fixture()
def new_york(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset is not available on this platform")
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture()
def utc_db(tmp_path):
    db = tmp_path / "meta.db"
    initialize_database(db)
    rows = [
        # 02:30 UTC on Aug 2 is 22:30 on Aug 1 in New York (EDT, UTC-4).
        ("2026-08-02 02:30:00", "cam1", "late.mp4"),
        # 14:00 UTC is 10:00 in New York.
        ("2026-08-02 14:00:00", "cam1", "morning.mp4"),
    ]
    with get_connection(db) as conn:
        for ts, cam, path in rows:
            conn.execute(
                "INSERT INTO segments (timestamp, camera_id, file_path, target_detected,"
                " roi_count, file_size, duration) VALUES (?,?,?,1,1,1000,10.0)",
                (ts, cam, path))
    return str(db)


def _paths(result):
    return {s["file_path"] for s in result["segments"]}


def test_after_9pm_uses_local_hours(new_york, utc_db):
    assert _paths(search("after 9pm", utc_db)) == {"late.mp4"}


def test_morning_uses_local_hours(new_york, utc_db):
    assert _paths(search("in the morning", utc_db)) == {"morning.mp4"}


def test_date_uses_the_local_day(new_york, utc_db):
    assert _paths(search("on 2026-08-01", utc_db)) == {"late.mp4"}
    assert _paths(search("on 2026-08-02", utc_db)) == {"morning.mp4"}


# S13-038 -------------------------------------------------------------------

def test_tk_picker_that_cannot_open_is_unavailable(monkeypatch):
    # tkinter exits nonzero when there is no display to draw on.
    class _Failed:
        returncode = 1
        stdout = ""

    monkeypatch.setattr(native_dialog.sys, "platform", "linux")
    monkeypatch.setattr(native_dialog.subprocess, "run", lambda *a, **k: _Failed())
    with pytest.raises(native_dialog.DialogUnavailable):
        native_dialog.pick_folder_strict("x")
    assert native_dialog.pick_folder("x") == ""


def _browse(remote_addr="127.0.0.1"):
    gui_module.app.config["TESTING"] = True
    client = gui_module.app.test_client()
    return client.get("/api/library/browse_folder",
                      environ_base={"REMOTE_ADDR": remote_addr}).get_json()


def test_browse_reports_no_dialog(monkeypatch):
    def unavailable(*a, **k):
        raise native_dialog.DialogUnavailable("no display")

    monkeypatch.setattr(native_dialog, "pick_folder_strict", unavailable)
    assert _browse() == {"path": "", "error": "no_dialog"}


def test_browse_from_another_device_uses_the_in_app_browser(monkeypatch):
    monkeypatch.setattr(native_dialog, "pick_folder_strict",
                        lambda *a, **k: pytest.fail("dialog opened for a remote client"))
    assert _browse("192.168.1.50")["error"] == "not_local"


def test_browse_returns_the_chosen_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(native_dialog, "pick_folder_strict", lambda *a, **k: str(tmp_path))
    assert _browse() == {"path": str(tmp_path)}
