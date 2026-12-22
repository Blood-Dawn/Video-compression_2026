"""
tests/repo/test_scripts_low_sec.py  (S30-012, S31-015, S31-029, S31-032, S31-037)

Low severity hardening in the helper scripts: no leftover secret folders,
safe PATH order, no bare assert on input, no e-mail addresses in a tracked
file name, and no shared build log name.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def planner():
    return _load(SCRIPTS / "data" / "update_planner.py")


def test_a_row_without_closing_pipe_is_a_value_error_naming_the_row(planner):
    with pytest.raises(ValueError, match="malformed table row"):
        planner._split_row("| a | b")


def test_an_escaped_pipe_does_not_split_a_cell(planner):
    assert planner._split_row(r"| a \| b | c |") == [r"a \| b", "c"]


def _export(planner, monkeypatch, tmp_path, name):
    import argparse
    row = {"Task Name": "3.1 Do thing", "Bucket Name": "B", "Assigned To": "Ann Lee",
           "Start Date": "", "Due Date": "", "Progress": "Not started", "Priority": "Medium", "Notes": ""}
    monkeypatch.setattr(planner, "read_csv_rows", lambda: [dict(row)])
    monkeypatch.setattr(planner, "load_email_map", lambda: {"Ann Lee": "ann@example.test"})
    args = argparse.Namespace(week=None, pending_only=False, output=str(tmp_path / name))
    return planner.cmd_export_flow(args)


def test_export_refuses_a_tracked_file_name_when_addresses_are_present(planner, monkeypatch, tmp_path):
    assert _export(planner, monkeypatch, tmp_path, "week3.json") == 2
    assert not (tmp_path / "week3.json").exists()


def test_export_writes_a_local_json_file(planner, monkeypatch, tmp_path):
    assert _export(planner, monkeypatch, tmp_path, "week3.local.json") == 0
    assert json.loads((tmp_path / "week3.local.json").read_text())[0]["assignedTo"] == "ann@example.test"


def test_pentest_probe_removes_its_state_unless_asked_to_keep_it():
    src = (SCRIPTS / "dev" / "pentest_probe.py").read_text(encoding="utf-8")
    assert 'atexit.register(shutil.rmtree, _TMP, ignore_errors=True)' in src
    assert '"--keep" in sys.argv' in src


def test_setup_script_puts_the_machine_path_first():
    ps = (SCRIPTS / "dev" / "setup_new_pc.ps1").read_text(encoding="utf-8")
    machine = ps.index("GetEnvironmentVariable('Path', 'Machine') + ';'")
    user = ps.index("GetEnvironmentVariable('Path', 'User')", machine)
    assert machine < user


def test_mobile_verify_log_name_is_unique_per_run():
    ps = (SCRIPTS / "dev" / "verify_mobile.ps1").read_text(encoding="utf-8")
    assert "svcs_verify_mobile_build_{0}_{1}.log" in ps
