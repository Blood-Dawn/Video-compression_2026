"""Correctness checks for the helper scripts (cleanup review S29 to S31).

Each test pins one way a script used to report success, or a meaningless
number, when the work had failed.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
_GROUPS = {
    "pipeline_characterize": SCRIPTS / "dev",
    "run_benchmark": SCRIPTS / "bench",
    "test_sr_honest": SCRIPTS / "bench",
}


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_script_{name}", _GROUPS[name] / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- demo.sh (S29-002)

def _fake_bin(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _run_demo(tmp_path: Path, *args: str) -> str:
    repo = tmp_path / "repo"
    (repo / "scripts" / "dev").mkdir(parents=True)
    shutil.copy(SCRIPTS / "dev" / "demo.sh", repo / "scripts" / "dev" / "demo.sh")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "uv_calls.txt"
    _fake_bin(bin_dir / "uv",
              f'if [[ " $* " == *" -c "* ]]; then echo 3.11; exit 0; fi\n'
              f'printf "%s\\n" "$@" > "{log}"\n')
    _fake_bin(bin_dir / "ffmpeg", 'echo "ffmpeg version 6.0"\n')
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    env.pop("VIRTUAL_ENV", None)
    res = subprocess.run(["bash", str(repo / "scripts" / "dev" / "demo.sh"), *args], cwd=repo,
                         env=env, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    return log.read_text()


def _arg_after(calls: str, flag: str) -> str:
    lines = calls.splitlines()
    return lines[lines.index(flag) + 1]


@pytest.mark.skipif(shutil.which("bash") is None or os.name == "nt", reason="needs bash")
def test_demo_mode_only_keeps_the_default_input(tmp_path):
    calls = _run_demo(tmp_path, "--mode", "mode1")
    assert _arg_after(calls, "--input") == "data/samples/test_clip.mp4"
    assert _arg_after(calls, "--mode") == "mode1"


@pytest.mark.skipif(shutil.which("bash") is None or os.name == "nt", reason="needs bash")
def test_demo_leading_path_is_still_the_input(tmp_path):
    calls = _run_demo(tmp_path, "my.mp4", "--mode", "mode2")
    assert _arg_after(calls, "--input") == "my.mp4"
    assert _arg_after(calls, "--mode") == "mode2"


# ------------------------------------------------- pipeline_characterize (S30-017)

def _mode(files, db):
    return {"secs": 1.0, "files": files, "db": db}


GOOD_DB = {"segments": 2, "roi_detections": 5, "segments_with_targets": 1,
           "bytes": 2000, "duration": 120.0}


def _good_run():
    return {
        "mode0": _mode([["a.mp4", 1000, "sha-a", "md5-a"]], dict(GOOD_DB)),
        "mode2": _mode([["b.mp4", 900, "sha-b", "md5-b"]], dict(GOOD_DB)),
    }


def _compare(tmp_path, before, after) -> int:
    char = _load("pipeline_characterize")
    for name, data in (("before", before), ("after", after)):
        d = tmp_path / name
        d.mkdir(exist_ok=True)
        (d / "result.json").write_text(json.dumps(data))
    return char.compare(str(tmp_path / "before"), str(tmp_path / "after"))


def test_characterize_identical_runs_pass(tmp_path):
    assert _compare(tmp_path, _good_run(), _good_run()) == 0


def test_characterize_two_empty_runs_fail(tmp_path):
    empty = {"mode0": _mode([], {}), "mode2": _mode([], {})}
    assert _compare(tmp_path, empty, json.loads(json.dumps(empty))) == 1


def test_characterize_missing_frame_md5_fails(tmp_path):
    before, after = _good_run(), _good_run()
    before["mode0"]["files"][0][3] = ""
    after["mode0"]["files"][0][3] = ""
    assert _compare(tmp_path, before, after) == 1


def test_characterize_renamed_file_fails(tmp_path):
    after = _good_run()
    after["mode2"]["files"][0][0] = "renamed.mp4"
    assert _compare(tmp_path, _good_run(), after) == 1


def test_characterize_mode_only_in_after_fails(tmp_path):
    after = _good_run()
    after["mode3"] = _mode([["c.mp4", 10, "s", "m"]], dict(GOOD_DB))
    assert _compare(tmp_path, _good_run(), after) == 1


def test_characterize_mode2_size_tolerance(tmp_path):
    after = _good_run()
    after["mode2"]["files"][0][1] += 64
    after["mode2"]["files"][0][2] = "other-sha"
    after["mode2"]["files"][0][3] = "other-md5"
    assert _compare(tmp_path, _good_run(), after) == 0
    after["mode2"]["files"][0][1] += 1
    assert _compare(tmp_path, _good_run(), after) == 1


def test_characterize_ffmpeg_failure_raises(monkeypatch):
    char = _load("pipeline_characterize")
    monkeypatch.setattr(char.subprocess, "run", lambda *a, **k: types.SimpleNamespace(
        returncode=1, stdout="", stderr="moov atom not found"))
    with pytest.raises(RuntimeError, match="moov atom"):
        char._frames_md5("broken.mp4")


# ------------------------------------------------------- run_all_cdnet (S30-032)

_CDNET_DRIVER = r"""
import importlib.util, os, sys
sys.path.insert(0, os.path.dirname(sys.argv[1]))
spec = importlib.util.spec_from_file_location("rac", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.ALL_SCENES = mod.ALL_SCENES[:2] if sys.argv[4] == "missing" else []
sys.argv = ["run_all_cdnet.py", "--dataset-root", sys.argv[2], "--log-file", sys.argv[3]]
sys.exit(mod.main())
"""


@pytest.mark.parametrize("scenes,expected", [("none", 0), ("missing", 1)])
def test_run_all_cdnet_exit_status_means_something(tmp_path, scenes, expected):
    pytest.importorskip("cv2")
    res = subprocess.run(
        [sys.executable, "-c", _CDNET_DRIVER, str(SCRIPTS / "bench" / "run_all_cdnet.py"),
         str(tmp_path / "no_dataset"), str(tmp_path / "batch.log"), scenes],
        cwd=ROOT, capture_output=True, text=True, timeout=120)
    # 120 was the old status for every run: the shutdown flush of a closed tee.
    assert res.returncode == expected, res.stdout[-2000:] + res.stderr[-2000:]
    assert "Batch complete" in (tmp_path / "batch.log").read_text(encoding="utf-8")
    assert "Exception ignored" not in res.stderr


# ------------------------------------------------------- run_benchmark (S30-037)

class _NoFrames:
    total_frames = 0

    def __init__(self, *_a, **_k):
        pass

    def get_scene_name(self):
        return "scene"

    def get_warmup_frames(self, fallback=120):
        return 0

    def read(self):
        return False, None

    def release(self):
        pass


@pytest.fixture
def bench(monkeypatch):
    pytest.importorskip("cv2")
    mod = _load("run_benchmark")
    monkeypatch.setattr(mod, "FrameSource", _NoFrames)
    monkeypatch.setattr(mod, "BackgroundSubtractor", lambda method="MOG2": None)
    monkeypatch.setattr(mod.shutil, "which", lambda _name: "/usr/bin/ffmpeg")
    return mod


def test_benchmark_failed_selective_encode_returns_nothing(bench, monkeypatch, tmp_path):
    monkeypatch.setattr(bench.subprocess, "run", lambda *a, **k: types.SimpleNamespace(
        returncode=1, stdout=b"", stderr=b"Unknown encoder 'libx264'"))
    out = tmp_path / "sel.mp4"
    assert bench.encode_selective(str(tmp_path / "in.mp4"), str(out)) == {}


def test_benchmark_failed_encode_never_yields_a_row(bench, monkeypatch, tmp_path):
    clip = tmp_path / "in.mp4"
    clip.write_bytes(b"x" * 5000)
    monkeypatch.setattr(bench.subprocess, "run", lambda *a, **k: types.SimpleNamespace(
        returncode=1, stdout=b"", stderr=b"boom"))
    # The old code produced selective_ratio = 5000 / max(0, 1) = 5000 here.
    assert bench.benchmark_one(str(clip)) == {}


# ------------------------------------------------------- run_tests.ps1 (S31-005)

def test_run_tests_ps1_exits_with_the_pytest_status():
    text = (SCRIPTS / "dev" / "run_tests.ps1").read_text(encoding="utf-8")
    lines = [ln.strip() for ln in text.splitlines()]
    pytest_line = next(i for i, ln in enumerate(lines) if ln.startswith("uv run --no-sync pytest"))
    following = [ln for ln in lines[pytest_line + 1:] if ln and not ln.startswith("#")]
    assert following[0] == "$testExit = $LASTEXITCODE"
    assert [ln for ln in lines if ln][-1] == "exit $testExit"


# ------------------------------------------------------- test_sr_honest (S31-021)

def test_sr_honest_refuses_a_bicubic_only_run():
    pytest.importorskip("cv2")
    sr = _load("test_sr_honest")
    assert sr.sr_unavailable_reason(None)
    assert "bicubic" in sr.sr_unavailable_reason(types.SimpleNamespace(backend="bicubic"))
    assert sr.sr_unavailable_reason(types.SimpleNamespace(backend="opencv_dnn")) is None
