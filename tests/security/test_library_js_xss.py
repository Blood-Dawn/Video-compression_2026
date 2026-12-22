"""
tests/security/test_library_js_xss.py

Phase 1 audit S13-034 (critical) and S13-035: library.js put a file name inside
aria-label="..." after an escaper that left double quotes alone, so a file named
`x" autofocus onfocus="..." y=".mp4` became real attributes (stored XSS; a paired
phone chooses upload file names). The Library checkbox and the Trash rows are now
built with DOM calls, and _esc escapes quotes as well.

Author: Bloodawn (KheivenD), 2026-12-18 (cleanup phase 2, security pass).
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[2] / "src" / "surveillance" / "server" / "web" / "static" / "js" / "library.js"
TRASH_JS = JS.with_name("library_trash.js")
HOSTILE = 'x" autofocus onfocus="fetch(\'/api/x\')" y=".mp4'


def _source() -> str:
    return JS.read_text(encoding="utf-8")


def _function(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    depth, i = 0, src.index("{", start)
    for j in range(i, len(src)):
        depth += src[j] == "{"
        depth -= src[j] == "}"
        if depth == 0:
            return src[start:j + 1]
    raise AssertionError(name)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_esc_neutralises_quotes_so_a_file_name_cannot_close_an_attribute():
    code = _function(_source(), "_esc") + f"\nprocess.stdout.write(_esc({HOSTILE!r}));"
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout
    assert '"' not in out and "'" not in out
    assert "&quot;" in out and "&#39;" in out


def test_library_checkbox_is_not_built_from_an_html_string():
    src = _source()
    assert "aria-label=\"Select ' + _esc" not in src
    render = src[src.index('chk.className = "x-check"'):]
    render = render[:render.index("thumb.appendChild(chk)")]
    assert "innerHTML" not in render
    assert 'setAttribute("aria-label", "Select " + v.name)' in render


def test_trash_rows_are_built_with_dom_calls_and_keep_paths_out_of_attributes():
    body = _function(TRASH_JS.read_text(encoding="utf-8"), "_trashRender")
    assert "innerHTML" not in body
    assert "data-path" not in body and "dataset.path" not in body
    assert 'setAttribute("aria-label", "Select " + i.name)' in body
    assert "name.textContent = i.name" in body


def test_no_remaining_attribute_built_from_esc_with_a_file_name():
    # Any future `attr="..." + _esc(` shape is the same bug again.
    assert not re.search(r'="\'?\s*\+\s*_esc\(', _source())
