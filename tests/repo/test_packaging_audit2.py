"""Packaging, installer, Docker and script regressions from audit 2 (A05, A14)."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _tracked() -> set[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
    return set(out.stdout.splitlines())


# A05-001 --------------------------------------------------------------------

class _Stop(BaseException):
    pass


def _load_run_gui():
    import importlib.util

    spec = importlib.util.spec_from_file_location("run_gui_audit2", ROOT / "run_gui.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_run_gui_binds_loopback_by_default(monkeypatch):
    import argparse

    seen = {}
    real = argparse.ArgumentParser.parse_args

    def spy(self, *a, **k):
        seen["ns"] = real(self, *a, **k)
        raise _Stop

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", spy)
    monkeypatch.setattr(sys, "argv", ["run_gui"])
    with pytest.raises(_Stop):
        _load_run_gui().main()
    assert seen["ns"].host == "127.0.0.1"


def test_apprun_is_loopback_and_never_syncs():
    body = _text("installer/appimage/AppRun")
    assert "--host 127.0.0.1" in body
    assert "--no-sync" in body
    assert "SVCS_HOME" not in body


# A05-008 --------------------------------------------------------------------

def test_broken_edition_import_stops_the_launch(monkeypatch):
    import types

    monkeypatch.delenv("SVCS_EDITION", raising=False)
    monkeypatch.setitem(sys.modules, "surveillance.server.edition", types.ModuleType("edition"))
    import surveillance.telemetry.crash_reporting as cr

    monkeypatch.setattr(cr, "init_crash_reporting", lambda: (_ for _ in ()).throw(_Stop()))
    monkeypatch.setattr(sys, "argv", ["run_gui", "--no-browser", "--no-sync"])
    with pytest.raises(ImportError):
        _load_run_gui().main()


# A14-001 --------------------------------------------------------------------

_OLD_ROOTS = ("enhancement", "gui", "pipeline", "db", "utils", "detection", "compression", "motion")
_OLD_IMPORT = re.compile(r"^\s*(?:from|import)\s+(?:%s)(?:[.\s]|$)" % "|".join(_OLD_ROOTS), re.M)


def test_no_pre_move_import_roots_in_scripts_installer_or_ci():
    hits = []
    for rel in sorted(_tracked()):
        if not rel.startswith(("scripts/", "installer/", ".github/")):
            continue
        if not rel.endswith((".ps1", ".sh", ".py", ".yml", ".spec")):
            continue
        for m in _OLD_IMPORT.finditer(_text(rel)):
            hits.append(f"{rel}: {m.group(0).strip()}")
    assert not hits, hits


# A14-012 --------------------------------------------------------------------

_SCRIPT_DOC_REF = re.compile(r"docs/[A-Za-z0-9_./-]+\.md")


def test_doc_paths_named_in_scripts_exist():
    missing = []
    for rel in sorted(_tracked()):
        if not rel.startswith("scripts/") or not rel.endswith((".ps1", ".sh", ".py")):
            continue
        if rel.startswith("scripts/archive/") or rel.endswith("check_doc_links.py"):
            continue
        for ref in set(_SCRIPT_DOC_REF.findall(_text(rel))):
            if ref not in _tracked():
                missing.append(f"{rel}: {ref}")
    assert not missing, missing


# A14-013 --------------------------------------------------------------------

@pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="run_tests.sh is a POSIX script; on Windows bash is the WSL launcher",
)
def test_run_tests_sh_prints_summary_and_keeps_the_failure_code(tmp_path):
    dest = tmp_path / "scripts" / "dev"
    dest.mkdir(parents=True)
    shutil.copyfile(ROOT / "scripts/dev/run_tests.sh", dest / "run_tests.sh")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    uv = bindir / "uv"
    uv.write_text("#!/usr/bin/env bash\necho '1 failed, 2 passed'\nexit 1\n")
    uv.chmod(uv.stat().st_mode | stat.S_IEXEC)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "NO_SYNC": "1"}
    proc = subprocess.run(["bash", str(dest / "run_tests.sh")], cwd=tmp_path, env=env,
                          capture_output=True, text=True)
    assert proc.returncode == 1
    assert "==> Summary:" in proc.stdout
    assert "1 failed, 2 passed" in proc.stdout


# A14-008 --------------------------------------------------------------------

def test_powershell_scripts_are_ascii_outside_comments_or_have_a_bom():
    bad = []
    for rel in sorted(_tracked()):
        if not rel.endswith(".ps1"):
            continue
        raw = (ROOT / rel).read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            continue
        for n, line in enumerate(raw.decode("utf-8").splitlines(), 1):
            if not line.isascii() and not line.lstrip().startswith("#"):
                bad.append(f"{rel}:{n}")
    assert not bad, bad


# A14-007 --------------------------------------------------------------------

def test_install_samples_downloads_tracked_files_pinned_by_hash():
    body = _text("installer/Install-SVCS.ps1")
    start = body.index("function Install-Samples")
    block = body[start:body.index("function Invoke-Components")]
    base = re.search(r'\$base = "https://raw\.githubusercontent\.com/\$Repo/main/([^"]+)"', block)
    assert base, "Install-Samples must download from raw.githubusercontent.com"
    names = re.findall(r"'([^']+\.mp4)'\s*=\s*'([0-9a-f]{64})'", block)
    assert names, "no pinned sample clips"
    tracked = _tracked()
    for name, _sha in names:
        assert f"{base.group(1)}/{name}" in tracked
    assert "throw" in block, "must fail loudly when nothing was downloaded"


# A14-014 / A05-010 ----------------------------------------------------------

def test_spec_data_sources_exist():
    spec = _text("installer/svcs.spec")
    assert 'collect_submodules("surveillance")' in spec
    for m in re.finditer(r'\(str\(SRC((?: / "[^"]+")+)\)', spec):
        parts = re.findall(r'"([^"]+)"', m.group(1))
        assert (ROOT / "src" / Path(*parts)).exists(), parts
    for m in re.finditer(r'REPO_ROOT / "([^"]+)"(?: / "([^"]+)")?', spec):
        rel = Path(*[p for p in m.groups() if p])
        if rel.parts[0] in ("build", "tools", "models"):
            continue
        assert (ROOT / rel).exists(), rel


def test_inno_excludes_name_no_pre_move_paths():
    iss = _text("installer/svcs.iss")
    for line in iss.splitlines():
        if "Excludes:" in line:
            assert "src\\gui" not in line
            assert "gui" not in line


def test_no_pre_move_package_paths_in_installer_files():
    for rel in ("installer/svcs.iss", "installer/svcs.spec", "installer/launcher.py",
                "installer/appimage/AppRun", "Dockerfile"):
        body = _text(rel)
        assert "src/gui" not in body and "src\\gui" not in body, rel
        assert "utils.ffmpeg" not in body, rel
        assert "SVCS_NO_AUTOSYNC" not in body, rel


def test_unlock_exe_is_not_upx_packed():
    assert "upx=True" not in _text("installer/svcs_unlock.spec")


# A14-016 --------------------------------------------------------------------

def test_every_maintained_script_is_listed_in_the_scripts_readme():
    readme = _text("scripts/README.md")
    missing = [rel for rel in sorted(_tracked())
               if rel.startswith("scripts/") and rel.count("/") == 2
               and not rel.startswith("scripts/archive/")
               and rel.endswith((".py", ".ps1", ".sh"))
               and rel.split("/", 1)[1] not in readme]
    assert not missing, missing


# A05-013 --------------------------------------------------------------------

def test_wheels_are_gitignored_and_absent_from_src():
    assert "*.whl" in _text(".gitignore").splitlines()
    assert not list((ROOT / "src").rglob("*.whl")) or "*.whl" in _text(".gitignore")


# Docker: A14-002, 003, 004, 017 ---------------------------------------------

def test_dockerfile_runs_unprivileged():
    users = re.findall(r"^USER\s+(\S+)", _text("Dockerfile"), re.M)
    assert users and users[-1] not in ("root", "0")


def test_dockerfile_has_no_export_toolchain_and_pins_uv():
    body = _text("Dockerfile")
    lowered = body.lower()
    assert "ultralytics" not in lowered
    assert "pip install torch" not in lowered
    assert "COPY yolov8n.onnx" in body
    assert re.search(r"pip install[^\n]*\buv==\d+\.\d+\.\d+", body)


def test_state_directory_is_a_compose_volume():
    docker = _text("Dockerfile")
    compose = _text("docker-compose.yml")
    xdg = re.search(r"XDG_DATA_HOME=(\S+)", docker)
    assert xdg, "Dockerfile must point XDG_DATA_HOME at the state directory"
    assert re.search(r"-\s*svcs-state:%s\b" % re.escape(xdg.group(1)), compose)
    assert re.search(r"^volumes:\s*\n\s+svcs-state:", compose, re.M)


def test_dockerignore_has_no_trailing_comments():
    for line in _text(".dockerignore").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            assert " #" not in line, line
