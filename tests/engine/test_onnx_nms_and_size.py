"""NMS is per class, and the size warning compares against the real model size (audit A02-002, A02-008)."""

import logging
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
pytest.importorskip("cv2", reason="opencv not installed")

from surveillance.engine.detection import onnx_backend as ob  # noqa: E402
from tests.engine.test_onnx_input_shape_and_coords import (  # noqa: E402
    _N_ANCHORS, _N_CLASSES, _FakeSession, _bare_detector,
)

PERSON, BICYCLE = 0, 1


def _two_overlapping_classes() -> np.ndarray:
    pred = np.zeros((4 + _N_CLASSES, _N_ANCHORS), dtype=np.float32)
    for col, (cid, score, cx) in enumerate([(PERSON, 0.9, 300.0), (BICYCLE, 0.8, 310.0)]):
        pred[:4, col] = (cx, 300.0, 100.0, 200.0)
        pred[4 + cid, col] = score
    return pred[None, ...]


def test_overlapping_boxes_of_different_classes_both_survive():
    det = _bare_detector(imgsz=640)
    det._session = _FakeSession([1, 3, 640, 640], _two_overlapping_classes())
    dets = det.infer(np.zeros((640, 640, 3), np.uint8))
    assert {d.class_id for d in dets} == {PERSON, BICYCLE}


def test_same_class_duplicates_are_still_suppressed():
    pred = np.zeros((4 + _N_CLASSES, _N_ANCHORS), dtype=np.float32)
    for col, (score, cx) in enumerate([(0.9, 300.0), (0.8, 305.0)]):
        pred[:4, col] = (cx, 300.0, 100.0, 200.0)
        pred[4 + PERSON, col] = score
    det = _bare_detector(imgsz=640)
    det._session = _FakeSession([1, 3, 640, 640], pred[None, ...])
    assert len(det.infer(np.zeros((640, 640, 3), np.uint8))) == 1


def test_no_warning_when_the_default_file_already_has_the_requested_size(tmp_path, monkeypatch, caplog):
    default = tmp_path / "yolov8n.onnx"
    default.write_bytes(b"x")
    monkeypatch.setattr(ob, "_default_model_path", lambda: default)
    monkeypatch.setattr(ob, "_model_input_size", lambda path: 640)
    with caplog.at_level(logging.WARNING):
        assert ob.model_path_for_size(640) == default
    assert "not installed" not in caplog.text
    with caplog.at_level(logging.WARNING):
        ob.model_path_for_size(416)
    assert "not installed" in caplog.text
