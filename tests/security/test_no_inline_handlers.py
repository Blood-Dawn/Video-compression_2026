"""
tests/security/test_no_inline_handlers.py  (S06-025)

The dashboard ships a CSP with script-src 'self', which blocks inline
<script> blocks and on* attributes. These tests keep both out of the
template, and check that every data-on-* handler names a function that
exists, since a typo would otherwise fail silently in the browser.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import pytest  # noqa: E402
from surveillance.server.security.security_headers import SECURITY_HEADERS  # noqa: E402

WEB = SRC / "surveillance" / "server" / "web"
TEMPLATE = (WEB / "templates" / "index.html").read_text(encoding="utf-8")
JS_FILES = [p for p in sorted((WEB / "static" / "js").glob("*.js"))]
JS_TEXT = "\n".join(p.read_text(encoding="utf-8") for p in JS_FILES if p.name != "inline_events.js")

EVENT_ATTR = re.compile(r"""\son(click|change|input|keydown|focus|blur|toggle|submit|mouse\w+)\s*=""")


def test_csp_restricts_scripts_to_this_origin():
    csp = SECURITY_HEADERS["Content-Security-Policy"]
    assert "script-src 'self'" in csp
    assert "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]


def test_template_has_no_inline_event_attributes():
    assert EVENT_ATTR.findall(TEMPLATE) == []


def test_template_has_no_inline_script_block():
    for m in re.finditer(r"<script\b([^>]*)>", TEMPLATE):
        assert "src=" in m.group(1), f"inline <script> at offset {m.start()}"


def _declared(name: str) -> bool:
    root, _, rest = name.partition(".")
    pats = [rf"function\s+{re.escape(root)}\s*\(", rf"window\.{re.escape(root)}\s*=",
            rf"\bvar\s+{re.escape(root)}\b"]
    return any(re.search(p, JS_TEXT) for p in pats)


def test_every_data_on_handler_names_a_defined_function():
    names: set[str] = set()
    for text in (TEMPLATE, JS_TEXT):
        for m in re.finditer(r"""data-on-\w+=\\?["']([^"'\\]+)""", text):
            names.update(m.group(1).split())
        for m in re.finditer(r"""svcsOn\(\s*'\w+',\s*'([^']+)'""", text):
            names.add(m.group(1))
    names = {n for n in names if not n.startswith("@")}
    assert names, "no handlers found, the pattern is wrong"
    missing = sorted(n for n in names if not _declared(n))
    assert missing == [], f"handlers with no matching function: {missing}"


def test_every_builtin_used_in_the_template_exists():
    used = set(re.findall(r'data-on-\w+="(@[\w-]+)"', TEMPLATE))
    engine = (WEB / "static" / "js" / "inline_events.js").read_text(encoding="utf-8")
    for name in used:
        assert f"'{name}':" in engine, f"unknown built-in {name}"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_dispatcher_node_suite_passes():
    proc = subprocess.run(
        ["node", "--test", str(ROOT / "tests" / "js" / "inline_events.test.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
