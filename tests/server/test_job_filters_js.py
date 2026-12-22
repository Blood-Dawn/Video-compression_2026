"""
tests/server/test_job_filters_js.py

Recent Jobs filter and sort.

  * Runs the node --test suite for the pure logic in job_filters.js
    (tests/js/job_filters.test.js). Skipped when node is not installed, so a
    Python-only CI box still passes; the logic itself has no Python twin.
  * Checks the dashboard wiring: the script loads before ui.js, the toolbar
    containers exist, and ui.js reads the whole history (limit=100) so the
    filters see every kept job.
  * Checks the job records carry what the filters need: mode (and preset
    when one was chosen) for manual runs and auto-compress passes.

Author: Bloodawn (KheivenD), 2026-12-06 (Recent Jobs filter and sort).
"""

import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.server.services import autocompress_runner as ac  # noqa: E402
from surveillance.server.services import job_history as jh  # noqa: E402
from surveillance.server.services import pipeline_runner as pr  # noqa: E402

STATIC = SRC / "surveillance" / "server" / "web" / "static" / "js"
TEMPLATE = SRC / "surveillance" / "server" / "web" / "templates" / "index.html"


# ── node suite ────────────────────────────────────────────────────────────────

@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_node_suite_passes():
    proc = subprocess.run(
        ["node", "--test", str(ROOT / "tests" / "js" / "job_filters.test.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]


# ── dashboard wiring ──────────────────────────────────────────────────────────

def test_job_filters_script_loads_before_ui_js():
    html = TEMPLATE.read_text(encoding="utf-8")
    jf = html.index("js/job_filters.js")
    ui = html.index("js/ui.js'")
    assert jf < ui


def test_toolbar_containers_exist_and_start_hidden():
    html = TEMPLATE.read_text(encoding="utf-8")
    for needle in ('id="jobs-toolbar"', 'id="jf-q"', 'id="jf-sort"', 'id="jf-toggle"',
                   'id="jf-panel"', 'id="jf-chips"'):
        assert html.count(needle) == 1, needle
    # Without JS the controls would do nothing, so the toolbar starts hidden
    # and ui.js un-hides it once job_filters.js is present.
    assert 'id="jobs-toolbar" role="search" aria-label="Filter and sort recent jobs" hidden' in html
    assert 'aria-controls="jf-panel"' in html


def test_ui_js_reads_full_history_and_uses_the_filters():
    js = (STATIC / "ui.js").read_text(encoding="utf-8")
    body = js[js.index("async function loadRecentJobs()"):]
    body = body[:body.index("\n}\n")]
    assert "/api/jobs/recent?limit=100" in body
    assert "applyJobView" in js
    assert jh._MAX_JOBS == 100  # limit=100 above is "everything kept"


def test_job_filters_js_has_no_dom_access():
    """The pure half must stay runnable under node: no document/fetch use."""
    src = (STATIC / "job_filters.js").read_text(encoding="utf-8")
    for banned in ("document.", "fetch(", "localStorage.", "innerHTML"):
        assert banned not in src, banned


# ── job records carry mode and preset ─────────────────────────────────────────

def _capture_record_job(monkeypatch):
    seen = {}
    monkeypatch.setattr(jh, "record_job", lambda *a, **k: seen.update(k, _args=a))
    return seen


def test_pipeline_job_records_preset_when_chosen(tmp_path, monkeypatch):
    seen = _capture_record_job(monkeypatch)
    out = tmp_path / "out"
    out.mkdir()
    pr._record_job_history({"input_source": "0", "output_dir": str(out), "mode": "mode2",
                            "preset": "highway"}, None, time.time() - 1, None, 5, 1)
    assert seen["counts"]["mode"] == "mode2"
    assert seen["counts"]["preset"] == "highway"


def test_pipeline_job_without_preset_has_no_preset_key(tmp_path, monkeypatch):
    seen = _capture_record_job(monkeypatch)
    out = tmp_path / "out"
    out.mkdir()
    pr._record_job_history({"input_source": "0", "output_dir": str(out), "mode": "mode1"},
                           None, time.time() - 1, None, 5, 1)
    assert seen["counts"]["mode"] == "mode1"
    assert "preset" not in seen["counts"]


def test_autocompress_batch_job_records_mode_and_preset(tmp_path, monkeypatch):
    seen = _capture_record_job(monkeypatch)
    ac._record_batch_job(tmp_path, time.time() - 1, 1, [], False, [],
                         mode="mode3", preset="night")
    assert seen["_args"][0] == "autocompress"
    assert seen["counts"]["mode"] == "mode3"
    assert seen["counts"]["preset"] == "night"


def test_autocompress_batch_job_defaults_mode(tmp_path, monkeypatch):
    seen = _capture_record_job(monkeypatch)
    ac._record_batch_job(tmp_path, time.time() - 1, 1, [], False, [])
    assert seen["counts"]["mode"] == ac.DEFAULT_MODE
    assert "preset" not in seen["counts"]
