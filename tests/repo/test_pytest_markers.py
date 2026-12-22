"""The slow soak tests must stay out of the default run and the markers must be registered."""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _pytest_cfg():
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"]["ini_options"]


def test_slow_tests_are_deselected_by_default():
    assert "not slow" in _pytest_cfg()["addopts"]


def test_slow_and_integration_markers_are_registered():
    names = {m.split(":")[0].strip() for m in _pytest_cfg()["markers"]}
    assert {"slow", "integration"} <= names
