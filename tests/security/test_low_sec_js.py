"""
tests/security/test_low_sec_js.py  (S12-012, S12-066, S12-075, S12-095,
S12-102, S13-016, S13-025, S13-026, S14-022, S14-055, S15-007)

Static guards for the low severity dashboard script findings. Each check
names the line of source that carries the fix, so the fix cannot be dropped
without a test saying why it was there.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "src" / "surveillance" / "server" / "web" / "static" / "js"


def _src(name: str) -> str:
    return (JS / name).read_text(encoding="utf-8")


def test_row_numbers_and_timestamps_are_escaped_in_the_clip_tables():
    for name in ("files.js", "encryption.js"):
        text = _src(name)
        assert "${s.roi_count}" not in text and "${s.duration_s}" not in text, name
        assert "${formatTimestamp(s.timestamp)}" not in text, name
        assert "numText(s.roi_count)" in text, name


def test_color_table_uses_own_keys_only():
    assert "Object.hasOwn(_COLOR_HEX, colorVal)" in _src("encryption.js")


def test_closing_the_decrypt_dialog_clears_the_password():
    text = _src("files.js")
    body = text[text.index("function closeDecryptModal"):]
    body = body[:body.index("\n}\n")]
    assert "decrypt-password').value = ''" in body


def test_job_filters_look_up_own_keys_only():
    text = _src("job_filters.js")
    for expr in ("SORTS[sortKey]", "KINDS[v]", "MODE_NAMES[v]", "RANGES[s.range]"):
        assert expr in text
    assert re.search(r"own\(SORTS, sortKey\)", text)
    assert "own(KINDS, v)" in text and "own(MODE_NAMES, v)" in text and "own(RANGES, s.range)" in text


def test_cpu_card_numbers_and_lan_link_are_checked():
    text = _src("metrics.js")
    assert "numText(a.avg)" in text and "numText(a.n)" in text
    assert "protocol)" in text and "^https?:$" in text


def test_alert_thumbnail_must_be_a_same_origin_path():
    assert r"/^\/(?!\/)/.test(a.thumb" in _src("security_cam.js")


def test_encryption_secrets_are_only_sent_when_encrypt_is_on():
    text = _src("pipeline.js")
    assert "_encryptOn ? document.getElementById('encrypt-password').value : ''" in text


def test_release_link_must_be_https_and_opens_with_noopener():
    text = _src("setup.js")
    assert 'noopener,noreferrer' in text and r"/^https:\/\//.test(info.release_url)" in text


def test_discovered_camera_host_is_validated_before_building_a_url():
    text = _src("cameras.js")
    assert "A-Za-z0-9.\\-:\\[\\]" in text


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_job_filters_still_pass_with_prototype_keys():
    code = (
        "const fs=require('fs'),vm=require('vm');"
        "const ctx={window:{},console};ctx.self=ctx.window;vm.createContext(ctx);"
        f"vm.runInContext(fs.readFileSync({str(JS / 'job_filters.js')!r},'utf8'),ctx);"
        "const J=ctx.window.JobFilters;"
        "const out=J.sortJobs([{},{}],'constructor');"
        "if(!Array.isArray(out)) process.exit(1);"
    )
    proc = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
