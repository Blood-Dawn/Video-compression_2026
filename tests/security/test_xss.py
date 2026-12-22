"""
tests/security/test_xss.py  (SEC-014, SEC-D3)

Markup that scripts build from user-controlled text (file names, camera
URLs) must never turn that text into code. Handlers are wired through
data-on-* attributes whose arguments travel as escaped JSON (svcsOn), so a
file named `x';alert(1);'.mp4` stays a plain string. Static guards on the
source keep the old inline onclick form from coming back.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

JS = SRC / "surveillance" / "server" / "web" / "static" / "js"


def test_scan_videos_row_passes_the_path_as_a_json_argument():
    js = (JS / "pipeline.js").read_text(encoding="utf-8")
    assert "svcsOn('click', 'pickInputSourceVideo', [v])" in js
    assert "value='${escHtml(v)}'" not in js


def test_svcs_on_escapes_quotes_and_angle_brackets_in_attribute_values():
    js = (JS / "inline_events.js").read_text(encoding="utf-8")
    for needle in (".replace(/&/g, '&amp;')", ".replace(/\"/g, '&quot;')",
                   ".replace(/</g, '&lt;')", ".replace(/>/g, '&gt;')"):
        assert needle in js, f"attrEsc lost {needle}"
    assert "JSON.stringify(args)" in js


def test_no_generated_markup_uses_an_inline_handler_attribute():
    pattern = re.compile(r"""[\s"'`]on(click|change|input|keydown|focus|blur|toggle|submit|mouse\w+)\s*=\s*\\?["']""")
    for path in sorted(JS.glob("*.js")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith(("*", "//")):
                continue
            assert not pattern.search(line), f"{path.name}:{n} builds an inline handler"
