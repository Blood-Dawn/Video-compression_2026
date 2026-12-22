"""The dashboard must not execute scripts fetched from a third-party host.

A CDN script tag (especially an unpinned one such as hls.js@latest) lets a
changed or compromised upstream release run inside the dashboard. Scripts are
vendored under src/surveillance/server/web/static/js/vendor instead.
"""

import re
from pathlib import Path

_TEMPLATES = Path(__file__).resolve().parents[2] / "src" / "surveillance" / "server" / "web" / "templates"
_EXTERNAL_SCRIPT = re.compile(r"<script\b[^>]*\bsrc\s*=\s*[\"']?(?:https?:)?//", re.IGNORECASE)


def test_no_template_loads_an_external_script():
    offenders = []
    for path in sorted(_TEMPLATES.rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        for match in _EXTERNAL_SCRIPT.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{path.name}:{line}")
    assert not offenders, f"external <script src> found: {offenders}"


def test_vendored_hls_is_pinned_and_present():
    vendor = Path(__file__).resolve().parents[2] / "src" / "surveillance" / "server" / "web" / "static" / "js" / "vendor"
    assert (vendor / "hls.min.js").stat().st_size > 100_000
    assert "1.7.4" in (vendor / "README.md").read_text(encoding="utf-8")
    index = (_TEMPLATES / "index.html").read_text(encoding="utf-8")
    assert "js/vendor/hls.min.js" in index
    assert "hls.js@latest" not in index


_EXTERNAL_STYLESHEET = re.compile(r"<link\b[^>]*\bhref\s*=\s*[\"']?(?:https?:)?//", re.IGNORECASE)


def test_no_template_loads_an_external_stylesheet_or_font():
    offenders = []
    for path in sorted(_TEMPLATES.rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        for match in _EXTERNAL_STYLESHEET.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{path.name}:{line}")
    assert not offenders, f"external <link href> found: {offenders}"


def test_doc_paths_shown_by_the_dashboard_exist():
    root = Path(__file__).resolve().parents[2]
    web = root / "src" / "surveillance" / "server" / "web"
    missing = []
    for path in sorted(web.rglob("*")):
        if path.suffix not in (".html", ".js") or "vendor" in path.parts:
            continue
        for ref in set(re.findall(r"docs/[A-Za-z0-9_./-]+\.md", path.read_text(encoding="utf-8"))):
            if not (root / ref).is_file():
                missing.append(f"{path.name}: {ref}")
    assert not missing, missing
