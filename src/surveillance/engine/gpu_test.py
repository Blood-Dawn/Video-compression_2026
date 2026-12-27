"""
Proof for "Check GPU": the shipped detector, timed on the card and on the CPU.

Separate from gpu_use because it loads models, and the model loader reports to
gpu_use.

Author: Bloodawn (KheivenD), 2026-12-27 (GPU badge).
"""
from __future__ import annotations

import logging
import time

from surveillance.engine.detection.onnx_backend import _default_model_path
from surveillance.engine.onnx_runtime import create_session

log = logging.getLogger(__name__)


def _time_model(path, device: str) -> tuple[float, str]:
    """Milliseconds for one detector pass, and the provider that did it."""
    import numpy as np

    session = create_session(path, device)
    model_input = session.get_inputs()[0]
    shape = [d if isinstance(d, int) and d > 0 else fallback
             for d, fallback in zip(model_input.shape, (1, 3, 320, 320))]
    feed = {model_input.name: np.zeros(shape, np.float32)}
    session.run(None, feed)  # the first pass also loads the model onto the card
    began = time.perf_counter()
    session.run(None, feed)
    return (time.perf_counter() - began) * 1000, session.get_providers()[0]


def self_test() -> dict:
    """Run the shipped detector on the card and on the CPU, and time both."""
    path = _default_model_path()
    if not path.exists():
        return {"ok": False, "reason": "the detection model is not installed"}
    try:
        gpu_ms, provider = _time_model(path, "auto")
        cpu_ms, _ = _time_model(path, "cpu")
    except Exception as exc:  # noqa: BLE001 - drivers fail in many ways
        log.warning("GPU test failed: %s", exc)
        return {"ok": False, "reason": "the test model did not run (see the log)"}
    if provider == "CPUExecutionProvider":
        return {"ok": False, "reason": "the card refused the model, so it ran on the CPU"}
    return {"ok": True, "gpu_ms": round(gpu_ms, 1), "cpu_ms": round(cpu_ms, 1)}
