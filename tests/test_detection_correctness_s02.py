"""Correctness fixes from the S02 review of the detection package.

S02-011: a suppressed grid cell is rechecked, so a person entering it is found.
S02-012: a failing classifier keeps boxes for both backends and says so once.
S02-022: in a frozen build the ONNX models resolve inside the bundle.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

from surveillance.engine.motion.background_subtraction import ForegroundRegion
from surveillance.engine.detection import onnx_backend, pose_onnx_backend
from surveillance.engine.detection.object_filter import ObjectFilter


class _ScriptedOnnx:
    """Returns nothing until told to see a person."""

    def __init__(self):
        self.sees_person = False
        self.calls = 0

    def class_names_in(self, crop, conf=None):
        self.calls += 1
        return {"person"} if self.sees_person else set()


class _BrokenOnnx:
    def class_names_in(self, crop, conf=None):
        raise onnx_backend.InferenceFailed("boom")


def _make_filter(onnx) -> ObjectFilter:
    of = ObjectFilter(use_pose=False)
    of._onnx = onnx
    of._backend = "onnx"
    of._available = True
    return of


def _frame() -> np.ndarray:
    return np.zeros((240, 320, 3), dtype=np.uint8)


def _region() -> ForegroundRegion:
    return ForegroundRegion(x=100, y=100, w=60, h=60, area=3600)


def _suppress(of, frame):
    for _ in range(of.suppress_after + of.reclassify_every + 2):
        assert of.filter(frame, [_region()]) == []
    assert of._is_suppressed(100, 100, 60, 60), "the cell should be suppressed by now"


# S02-011 -------------------------------------------------------------------

def test_person_entering_suppressed_cell_is_found_within_recheck_window():
    onnx = _ScriptedOnnx()
    of = _make_filter(onnx)
    frame = _frame()
    _suppress(of, frame)

    onnx.sees_person = True
    found = any(of.filter(frame, [_region()]) for _ in range(of.suppress_recheck_every + 1))
    assert found, "a person in a suppressed cell was never detected"
    # The cell is cleared, so the following frames keep the box as well.
    assert not of._is_suppressed(100, 100, 60, 60)
    assert of.filter(frame, [_region()])


def test_suppressed_cell_still_saves_most_classifier_calls():
    onnx = _ScriptedOnnx()
    of = _make_filter(onnx)
    frame = _frame()
    _suppress(of, frame)
    before = onnx.calls
    for _ in range(of.suppress_recheck_every * 3):
        of.filter(frame, [_region()])
    assert onnx.calls - before <= 3


# S02-012 -------------------------------------------------------------------

def test_onnx_failure_keeps_boxes_and_warns_once(caplog):
    of = _make_filter(_BrokenOnnx())
    frame = _frame()
    with caplog.at_level("WARNING"):
        for _ in range(3):
            assert len(of.filter(frame, [_region()])) == 1
    assert of.detector_failing is True
    warnings = [r for r in caplog.records if "detector failing" in r.getMessage()]
    assert len(warnings) == 1


def _bare_detector(infer):
    det = onnx_backend.YoloOnnxDetector.__new__(onnx_backend.YoloOnnxDetector)
    det.confidence = 0.35
    det.last_infer_failed = False
    det.infer = infer
    return det


def test_class_names_in_raises_when_session_fails():
    def failing_infer(image):
        det.last_infer_failed = True
        return []

    det = _bare_detector(failing_infer)
    with pytest.raises(onnx_backend.InferenceFailed):
        det.class_names_in(np.zeros((8, 8, 3), dtype=np.uint8))


def test_class_names_in_returns_empty_set_for_a_clean_miss():
    det = _bare_detector(lambda image: [])
    assert det.class_names_in(np.zeros((8, 8, 3), dtype=np.uint8)) == set()


# S02-022 -------------------------------------------------------------------

_MODELS = [(onnx_backend, "yolov8n.onnx"), (pose_onnx_backend, "yolov8n-pose.onnx")]


@pytest.mark.parametrize("module,name", _MODELS)
def test_frozen_build_resolves_model_inside_bundle(monkeypatch, tmp_path, module, name):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert module._default_model_path() == Path(tmp_path) / name


@pytest.mark.parametrize("module,name", _MODELS)
def test_source_tree_resolves_model_at_repo_root(monkeypatch, module, name):
    monkeypatch.delattr(sys, "frozen", raising=False)
    repo = Path(module.__file__).resolve().parents[4]
    assert module._default_model_path() == repo / name
