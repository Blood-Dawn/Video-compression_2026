"""The ONNX detectors must be free to use the GPU when PyTorch is not installed.

The installer ships ONNX Runtime with DirectML and no PyTorch, so asking
PyTorch whether there is a GPU always answered "cpu" there.
"""
import sys

import pytest

from surveillance.engine.detection import onnx_backend, pose_onnx_backend
from surveillance.engine.detection.object_filter import ObjectFilter


class _Detector:
    seen: list = []

    def __init__(self, *args, device="auto", **kwargs):
        _Detector.seen.append(device)
        self.available = True


@pytest.fixture
def seen(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", None)  # as in the installed app
    monkeypatch.setattr(onnx_backend, "YoloOnnxDetector", _Detector)
    monkeypatch.setattr(pose_onnx_backend, "YoloPoseOnnxDetector", _Detector)
    _Detector.seen = []
    return _Detector.seen


@pytest.mark.parametrize("device", ["auto", "cpu"])
def test_onnx_detectors_get_the_requested_device_without_torch(seen, device):
    ObjectFilter(device=device, backend="onnx", use_pose=True)

    assert seen == [device, device]
