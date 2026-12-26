"""Which device a model runs on, and what happens when the graphics card fails.

A fake onnxruntime stands in, so these run on any machine.
"""
from __future__ import annotations

import sys
import threading
import time
from types import SimpleNamespace

import pytest

from surveillance.engine import onnx_runtime

CPU, DML, CUDA = "CPUExecutionProvider", "DmlExecutionProvider", "CUDAExecutionProvider"


class FakeSession:
    def __init__(self, ort, path, options, providers):
        self.ort, self.options = ort, options
        self.providers = [p if isinstance(p, str) else p[0] for p in providers]
        self.requested = providers

    def get_providers(self):
        return self.providers

    def get_inputs(self):
        return ["input"]

    def run(self, outputs, feeds):
        if feeds == "bad" or (self.providers[0] != CPU and self.ort.gpu_broken):
            raise RuntimeError("run failed")
        return [self.providers[0]]


@pytest.fixture
def fake_ort(monkeypatch):
    ort = SimpleNamespace(
        available=[DML, CPU], gpu_broken=False, gpu_wont_start=False, made=[],
        SessionOptions=lambda: SimpleNamespace(enable_mem_pattern=True, execution_mode=None),
        ExecutionMode=SimpleNamespace(ORT_SEQUENTIAL="sequential"),
    )
    ort.get_available_providers = lambda: ort.available

    def make(path, options=None, providers=None):
        if ort.gpu_wont_start and providers != [CPU]:
            raise RuntimeError("no device")
        session = FakeSession(ort, path, options, providers)
        ort.made.append(session)
        return session

    ort.InferenceSession = make
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    monkeypatch.delenv("SVCS_DEVICE", raising=False)
    monkeypatch.delenv("SVCS_GPU_ID", raising=False)
    return ort


@pytest.mark.parametrize("available, first", [
    ([DML, CPU], DML),
    ([CUDA, CPU], CUDA),
    ([CUDA, DML, CPU], CUDA),
    (["AzureExecutionProvider", CPU], CPU),
])
def test_picks_the_graphics_card_when_the_runtime_offers_one(fake_ort, available, first):
    fake_ort.available = available
    session = onnx_runtime.create_session("m.onnx")
    assert session.get_providers()[0] == first
    assert session.get_providers()[-1] == CPU


@pytest.mark.parametrize("device, env", [("cpu", None), ("auto", "cpu"), ("auto", "CPU ")])
def test_cpu_can_be_forced(fake_ort, monkeypatch, device, env):
    if env:
        monkeypatch.setenv("SVCS_DEVICE", env)
    assert onnx_runtime.create_session("m.onnx", device=device).get_providers() == [CPU]


def test_directml_gets_the_session_settings_it_requires(fake_ort):
    onnx_runtime.create_session("m.onnx")
    options = fake_ort.made[0].options
    assert options.enable_mem_pattern is False
    assert options.execution_mode == "sequential"


def test_a_second_graphics_card_can_be_chosen(fake_ort, monkeypatch):
    monkeypatch.setenv("SVCS_GPU_ID", "1")
    onnx_runtime.create_session("m.onnx")
    assert fake_ort.made[0].requested[0] == (DML, {"device_id": 1})


def test_a_card_that_will_not_start_leaves_the_model_on_cpu(fake_ort):
    fake_ort.gpu_wont_start = True
    assert onnx_runtime.create_session("m.onnx").get_providers() == [CPU]


def test_a_card_that_fails_mid_job_hands_over_to_cpu(fake_ort):
    session = onnx_runtime.create_session("m.onnx")
    assert session.run(None, "frame") == [DML]
    fake_ort.gpu_broken = True
    assert session.run(None, "frame") == [CPU]
    assert session.get_providers() == [CPU]


def test_bad_input_is_reported_and_does_not_give_up_on_the_card(fake_ort):
    session = onnx_runtime.create_session("m.onnx")
    with pytest.raises(RuntimeError):
        session.run(None, "bad")
    assert session.get_providers()[0] == DML


def test_directml_runs_one_call_at_a_time_across_all_models(fake_ort):
    # Two models running together crash DirectML on a real card, not just one.
    sessions = [onnx_runtime.create_session("a.onnx"), onnx_runtime.create_session("b.onnx")]
    running, most = [], []

    def watch(outputs, feeds):
        running.append(1)
        most.append(len(running))
        time.sleep(0.01)
        running.pop()
        return []

    for made in fake_ort.made:
        made.run = watch
    threads = [threading.Thread(target=s.run, args=(None, "frame")) for s in sessions * 3]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert max(most) == 1
