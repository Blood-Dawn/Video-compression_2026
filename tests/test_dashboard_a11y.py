"""Dashboard accessibility and copy fixes from the S15 and S16 reviews.

S15-047: the usage stats consent can be changed after the first-run banner.
S15-055 / S16-017: the zone editor works without a mouse (node suite).
S16-015: the section tabs and the activity drawer expose their state.
S16-034: no nameless buttons, no stray emoji leftovers in the template.
S16-038: Help names the cipher the code actually uses.

Author: Bloodawn (KheivenD)
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = (ROOT / "src" / "surveillance" / "server" / "web" / "templates" / "index.html").read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_node_suite_passes():
    proc = subprocess.run(
        ["node", "--test", str(ROOT / "tests" / "js" / "dashboard_a11y.test.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]


def test_usage_stats_toggle_exists():
    assert re.search(r'<input[^>]*type="checkbox"[^>]*id="usage-stats-toggle"', TEMPLATE)


def test_no_button_without_a_name():
    empty = re.findall(r"<button(?![^>]*aria-label)[^>]*>\s*</button>", TEMPLATE)
    assert empty == []


def test_no_emoji_cleanup_leftovers():
    assert "\ufe0f" not in TEMPLATE
    assert not re.search(r'<option value="[^"]*"> ', TEMPLATE)
    assert "Check the  box" not in TEMPLATE


def test_help_names_gcm_not_cbc():
    assert "AES-256-CBC" not in TEMPLATE


def test_home_tab_starts_as_current_page():
    assert re.search(r'class="tab-btn active"[^>]*aria-current="page"', TEMPLATE)


def test_activity_toggle_declares_its_drawer():
    tag = re.search(r'<button[^>]*id="global-activity-toggle"[^>]*>', TEMPLATE, re.S).group(0)
    assert 'aria-expanded="false"' in tag
    assert 'aria-controls="global-drawer"' in tag


def test_zone_canvas_has_a_name_and_a_keyboard_path():
    tag = re.search(r'<canvas[^>]*id="zone-canvas"[^>]*>', TEMPLATE, re.S).group(0)
    assert 'role="img"' in tag and "aria-label=" in tag
    for field in ("zone-x1", "zone-y1", "zone-x2", "zone-y2", "zone-shape-list"):
        assert f'id="{field}"' in TEMPLATE
