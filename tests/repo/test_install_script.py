"""
tests/repo/test_install_script.py

Structural tests for the WinUtil-style bootstrap installer/Install-SVCS.ps1
(R3.2b).

A PowerShell WPF GUI cannot be unit-tested (see the R3.2 honesty note); these
tests only assert the script exists, exposes the -DryRun / -WhatIf safety path,
carries the SVCS palette, offers the documented components, and is dash-free. If
PowerShell is available the script is also parse-checked (skipped otherwise).

Author: Bloodawn (KheivenD), 2026-06-21 (R3.2b - terminal installer).
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "installer" / "Install-SVCS.ps1"


@pytest.fixture(scope="module")
def text():
    return SCRIPT.read_text(encoding="utf-8")


def test_script_exists():
    assert SCRIPT.is_file(), "installer/Install-SVCS.ps1 is missing"


def test_has_dryrun_and_whatif_alias(text):
    assert "[switch]$DryRun" in text, "no -DryRun switch"
    assert "WhatIf" in text, "no -WhatIf alias for -DryRun"
    # The dry-run actually guards real work (prints WOULD ... lines).
    assert "WOULD" in text


def test_has_nogui_fallback(text):
    assert "[switch]$NoGui" in text
    assert "Show-ConsoleMenu" in text


def test_contains_svcs_palette(text):
    assert "#0a0e14" in text, "missing SVCS dark background hex"
    assert "#ffb900" in text, "missing SVCS amber accent hex"


def test_offers_documented_components(text):
    for key in ("core", "plates", "mediamtx", "samples"):
        assert f"'{key}'" in text, f"component {key!r} not offered"


def test_targets_winget_and_release(text):
    assert "Blood-Dawn.SVCS" in text          # winget id
    assert "releases/download" in text          # GitHub Release fallback
    assert "/VERYSILENT" in text                # silent Inno install


def test_is_dash_free():
    t = SCRIPT.read_text(encoding="utf-8")
    assert chr(0x2014) not in t and chr(0x2013) not in t, "em/en dash in the script"


@pytest.mark.skipif(shutil.which("pwsh") is None and shutil.which("powershell") is None,
                    reason="PowerShell not available to parse-check the script")
def test_powershell_parses_the_script():
    exe = shutil.which("pwsh") or shutil.which("powershell")
    code = (
        "$e=$null;$t=$null;"
        "[void][System.Management.Automation.Language.Parser]::ParseFile("
        f"'{SCRIPT.as_posix()}',[ref]$t,[ref]$e);"
        "if($e.Count -gt 0){$e|ForEach-Object{$_.Message};exit 1}else{exit 0}"
    )
    r = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", code],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, f"PowerShell parse errors:\n{r.stdout}\n{r.stderr}"


# ── Download verification (audit S28-001, S28-002) ───────────────────────────


def _core_body(t):
    return t[t.index("function Install-Core"):t.index("function Install-Plates")]


def test_installer_is_checked_against_sha256sums_before_it_runs(text):
    core = _core_body(text)
    assert "SHA256SUMS.txt" in core
    assert core.index("SHA256SUMS.txt") < core.index("Start-Process")
    # A mismatch and a missing entry both throw before Start-Process.
    assert core.index("throw", core.index("-ne $expected")) < core.index("Start-Process")
    assert "if (-not $expected)" in core
    # The old "compare it by eye after it already ran" message is gone.
    assert "Verify this against SHA256SUMS.txt" not in core


def test_installer_exit_code_decides_success(text):
    core = _core_body(text)
    assert "-PassThru" in core and "$proc.ExitCode -ne 0" in core
    assert core.index("$proc.ExitCode") < core.index("core install finished")


def test_a_winget_hash_mismatch_does_not_fall_back_to_a_download(text):
    core = _core_body(text)
    assert "-1978335215" in core
    assert core.index("-1978335215") < core.index("using the GitHub Release")


def test_mediamtx_zip_is_hash_checked_before_it_is_extracted(text):
    assert re.search(r"\$MediaMtxSha256 = '[0-9a-f]{64}'", text)
    body = text[text.index("function Install-MediaMtx"):text.index("function Install-Samples")]
    assert body.index("-ne $MediaMtxSha256") < body.index("Expand-Archive")


def _pwsh():
    import os
    extra = os.environ.get("SVCS_TEST_PWSH_DIR", "")
    return shutil.which("pwsh") or shutil.which("pwsh", path=extra or None)


@pytest.mark.skipif(_pwsh() is None, reason="pwsh not available")
@pytest.mark.parametrize("sums,name,want", [
    ("%s  SVCS-Setup-1.exe\n%s  other.zip\n" % ("a" * 64, "b" * 64), "SVCS-Setup-1.exe", "A" * 64),
    ("%s *SVCS-Setup-1.exe\r\n" % ("c" * 64), "SVCS-Setup-1.exe", "C" * 64),
    ("%s  SVCS-Setup-1.exe.sig\n" % ("d" * 64), "SVCS-Setup-1.exe", ""),
    ("not a checksum line\n", "SVCS-Setup-1.exe", ""),
])
def test_get_expected_sha256_reads_sums_files(text, sums, name, want):
    fn = text[text.index("function Get-ExpectedSha256"):text.index("# ── component installers")]
    script = fn + "\n$r = Get-ExpectedSha256 -SumsText @'\n" + sums + "'@ -FileName '" + name + "'\nWrite-Output \"[$r]\"\n"
    r = subprocess.run([_pwsh(), "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, timeout=120)
    assert r.stdout.strip() == f"[{want}]", r.stderr


# ── Inno Setup script (audit S28-018, S28-019) ───────────────────────────────

ISS = ROOT / "installer" / "svcs.iss"


def test_post_install_launch_drops_the_installers_admin_token():
    iss = ISS.read_text(encoding="utf-8")
    run = iss[iss.index("[Run]"):iss.index("[Code]")]
    assert "runasoriginaluser" in run


def test_silent_uninstall_never_deletes_app_data_and_default_answer_is_no():
    iss = ISS.read_text(encoding="utf-8")
    code = iss[iss.index("[Code]"):]
    assert "not UninstallSilent" in code
    assert "MB_YESNO or MB_DEFBUTTON2" in code
    assert code.index("UninstallSilent") < code.index("DelTree")
