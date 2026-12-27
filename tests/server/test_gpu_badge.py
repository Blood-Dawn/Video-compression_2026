"""
The GPU badge and the Check GPU proof: only work the card really did counts.

Author: Bloodawn (KheivenD), 2026-12-27 (GPU badge).
"""
import threading

import numpy as np
import pytest

from surveillance.engine import gpu_test, gpu_use, onnx_runtime


class _Session:
    def __init__(self, provider):
        self.provider = provider

    def get_providers(self):
        return [self.provider]

    def run(self, outputs, feeds):
        return [np.zeros(1)]


def _model(provider, name="yolov8n.onnx"):
    model = onnx_runtime.Model.__new__(onnx_runtime.Model)
    model._session = _Session(provider)
    model._path = name
    model._task = gpu_use.SHARPENING if "esr" in name else gpu_use.DETECTION
    return model


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(gpu_use, "_card_name", "Test Card")
    gpu_use.start()


def test_cpu_work_earns_no_badge():
    _model("CPUExecutionProvider").run(None, {})
    assert gpu_use.job_counts() == {}


def test_card_work_is_named_on_the_job():
    _model("DmlExecutionProvider").run(None, {})
    _model("CUDAExecutionProvider", "realesr-general-x4v3.onnx").run(None, {})
    assert gpu_use.job_counts() == {"gpu": ["detection", "sharpening"], "gpu_name": "Test Card"}


def test_another_thread_does_not_count_for_this_job():
    other = threading.Thread(target=_model("DmlExecutionProvider").run, args=(None, {}))
    other.start()
    other.join()
    assert gpu_use.job_counts() == {}


def test_gpu_info_runs_the_test_only_when_asked(monkeypatch):
    from surveillance.server.app import app

    monkeypatch.setattr(onnx_runtime, "gpu_provider", lambda device="auto": "DmlExecutionProvider")
    monkeypatch.setattr(gpu_test, "self_test", lambda: {"ok": True, "gpu_ms": 4.0, "cpu_ms": 40.0})
    client = app.test_client()
    plain = client.get("/api/gpu_info").get_json()
    assert plain["gpu_name"] == "Test Card" and "test" not in plain
    assert client.get("/api/gpu_info?test=1").get_json()["test"]["gpu_ms"] == 4.0


def test_self_test_reports_a_card_that_refused_the_model(monkeypatch):
    monkeypatch.setattr(gpu_test, "_time_model", lambda path, device: (5.0, "CPUExecutionProvider"))
    result = gpu_test.self_test()
    assert result["ok"] is False
