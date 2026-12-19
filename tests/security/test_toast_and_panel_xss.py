"""
tests/security/test_toast_and_panel_xss.py

Cleanup review S12-021, S12-022, S14-012, S15-001, S15-002: the toast
(pushNotif), demo result rows, plate reader results and dependency list put
server text (errors, file names, GitHub release notes, OCR output) into
innerHTML. These run the real functions in node against a tiny fake DOM and
check hostile text stays text.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS_DIR = Path(__file__).resolve().parents[2] / "src" / "surveillance" / "server" / "web" / "static" / "js"
HOSTILE = '<img src=x onerror="alert(1)">'

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

# A fake DOM: every element records text, children and any innerHTML write.
FAKE_DOM = r"""
const htmlWrites = [];
function el(tag) {
  const e = {
    tag, className: '', title: '', style: {}, children: [], listeners: {},
    _text: '', _html: '',
    appendChild(c) { this.children.push(c); return c; },
    addEventListener(t, fn) { this.listeners[t] = fn; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    remove() {},
    get textContent() { return this._text + this.children.map(c => c.textContent).join(''); },
    set textContent(v) { this._text = String(v); this.children = []; },
    get innerHTML() { return this._html; },
    set innerHTML(v) { this._html = String(v); htmlWrites.push(String(v)); },
  };
  return e;
}
const nodes = {};
global.document = {
  createElement: el,
  getElementById(id) { return nodes[id] || (nodes[id] = el('div')); },
};
global.window = global;
global.setTimeout = () => 0;
"""


def _function(path: Path, name: str) -> str:
    src = path.read_text(encoding="utf-8")
    start = src.index(f"function {name}(")
    if src[max(0, start - 6):start] == "async ":
        start -= 6
    depth, i = 0, src.index("{", start)
    for j in range(i, len(src)):
        depth += src[j] == "{"
        depth -= src[j] == "}"
        if depth == 0:
            return src[start:j + 1]
    raise AssertionError(name)


def _run(code: str) -> dict:
    out = subprocess.run(["node", "-e", FAKE_DOM + code], capture_output=True,
                         text=True, check=True, timeout=30).stdout
    return json.loads(out)


def test_toast_shows_hostile_title_message_and_labels_as_text():
    code = _function(JS_DIR / "demo.js", "pushNotif") + f"""
    let clicked = 0;
    const card = pushNotif({HOSTILE!r}, {HOSTILE!r} + '\\nline two', 'info',
                           [{{label: {HOSTILE!r}, fn: () => clicked++}}], 0);
    const body = card.children[0];
    const btn = body.children[2].children[0];
    btn.listeners.click();
    process.stdout.write(JSON.stringify({{
      writes: htmlWrites, title: body.children[0].textContent,
      msg: body.children[1].textContent, label: btn.textContent, clicked,
    }}));
    """
    r = _run(code)
    assert r["writes"] == []
    assert r["title"] == HOSTILE and r["label"] == HOSTILE
    assert r["msg"] == HOSTILE + "\nline two"
    assert r["clicked"] == 1


def test_demo_result_rows_keep_label_and_url_out_of_markup():
    code = (_function(JS_DIR / "demo.js", "_demoRenderResults") + f"""
    let played = null;
    function _demoCollectPlayables() {{ return [{{label: {HOSTILE!r}, url: "/x');alert(1);//"}}]; }}
    function _demoPlayResult(u, l) {{ played = [u, l]; }}
    _demoRenderResults({{}});
    const row = document.getElementById('demo-result-list').children[0];
    row.children[1].listeners.click();
    process.stdout.write(JSON.stringify({{writes: htmlWrites, label: row.children[0].textContent, played}}));
    """)
    r = _run(code)
    assert r["writes"] == []
    assert r["label"] == HOSTILE
    assert r["played"] == ["/x');alert(1);//", HOSTILE]


def test_plate_results_escape_ocr_text_backend_and_warnings():
    code = (_function(JS_DIR / "ui.js", "escHtml")
            + _function(JS_DIR / "plates.js", "_verdictColor")
            + _function(JS_DIR / "plates.js", "_renderPlateResults") + f"""
    function _setPlateStatus() {{}}
    _renderPlateResults({{
      backend: {HOSTILE!r}, sr_backend: {HOSTILE!r}, frames_examined: 3,
      candidate_plates: [{{text: {HOSTILE!r}, verdict: {HOSTILE!r}, confidence: 0.9,
                           votes: 2, frames: [1, 2]}}],
      warnings: ['could not read ' + {HOSTILE!r}],
    }}, false);
    process.stdout.write(JSON.stringify({{html: document.getElementById('plate-modal-body').innerHTML}}));
    """)
    html = _run(code)["html"]
    assert "<img" not in html.lower()
    assert "&lt;img" in html


def test_dependency_list_shows_paths_as_text():
    code = (_function(JS_DIR / "setup.js", "checkDependencies") + f"""
    global.fetch = async () => ({{ json: async () => ({{dependencies: {{
      ffmpeg: {{present: true, path: {HOSTILE!r}}}, mediamtx: {{present: false}} }}}}) }});
    checkDependencies().then(() => {{
      const out = document.getElementById('help-deps-result');
      process.stdout.write(JSON.stringify({{writes: htmlWrites, text: out.textContent}}));
    }});
    """)
    r = _run(code)
    assert r["writes"] == []
    assert HOSTILE in r["text"] and "[missing] mediamtx" in r["text"]


def test_dead_search_demo_code_is_gone():
    src = (JS_DIR / "demo.js").read_text(encoding="utf-8")
    assert "loadSearchDemoVideos" not in src and "playSearchDemoVid" not in src
