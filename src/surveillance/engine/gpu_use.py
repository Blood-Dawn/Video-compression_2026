"""
What actually ran on the graphics card, and which card that is.

``note()`` is called where the card does real work. A job calls ``start()``
before it begins and ``tasks()`` when it ends, so its history entry says what
the card did for that job and nothing else. The record is per thread, because a
search index being built while a video compresses must not count for the video.

Author: Bloodawn (KheivenD), 2026-12-27 (GPU badge).
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time

log = logging.getLogger(__name__)

DETECTION = "detection"
SHARPENING = "sharpening"
ENCODING = "encoding"

_local = threading.local()


def start() -> None:
    """Forget what this thread did before; a new job begins."""
    _local.tasks = set()


def note(task: str) -> None:
    """Record that the graphics card just did ``task`` on this thread."""
    if not hasattr(_local, "tasks"):
        _local.tasks = set()
    _local.tasks.add(task)


def tasks() -> list[str]:
    """What the card did on this thread since ``start()``."""
    return sorted(getattr(_local, "tasks", ()))


def gpu_id() -> int:
    try:
        return max(0, int(os.environ.get("SVCS_GPU_ID", "0")))
    except ValueError:
        return 0


def _dxgi_adapter_names() -> list[str]:
    """Card names in the order DirectML numbers them (Windows only)."""
    import ctypes
    import uuid
    from ctypes import wintypes

    class Desc(ctypes.Structure):
        _fields_ = [("Description", ctypes.c_wchar * 128),
                    ("VendorId", wintypes.UINT), ("DeviceId", wintypes.UINT),
                    ("SubSysId", wintypes.UINT), ("Revision", wintypes.UINT),
                    ("DedicatedVideoMemory", ctypes.c_size_t),
                    ("DedicatedSystemMemory", ctypes.c_size_t),
                    ("SharedSystemMemory", ctypes.c_size_t),
                    ("LuidLow", wintypes.DWORD), ("LuidHigh", wintypes.LONG),
                    ("Flags", wintypes.UINT)]

    def method(obj, index, *argtypes):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        call = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(table[index])
        return lambda *args: call(obj, *args)

    iid = (ctypes.c_byte * 16).from_buffer_copy(
        uuid.UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le)  # IDXGIFactory1
    factory = ctypes.c_void_p()
    if ctypes.windll.dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)) < 0:
        return []
    names = []
    try:
        for i in range(16):
            adapter = ctypes.c_void_p()
            enum = method(factory, 12, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))
            if enum(i, ctypes.byref(adapter)) < 0:
                break
            try:
                desc = Desc()
                method(adapter, 10, ctypes.POINTER(Desc))(ctypes.byref(desc))
                names.append(desc.Description)
            finally:
                method(adapter, 2)()  # Release
    finally:
        method(factory, 2)()
    return names


_card_name: str | None = None


def card_name() -> str | None:
    """The name of the card the models run on, or None when it cannot be read."""
    global _card_name
    if _card_name is None:
        try:
            names = _dxgi_adapter_names() if sys.platform == "win32" else []
            if not names:
                import torch
                names = [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())]
            _card_name = names[gpu_id()] if gpu_id() < len(names) else ""
        except Exception as exc:  # noqa: BLE001 - a name is a nicety, never a failure
            log.debug("Could not read the graphics card name: %s", exc)
            _card_name = ""
    return _card_name or None


def _time_model(path, device: str) -> tuple[float, str]:
    """Milliseconds for one detector pass, and the provider that did it."""
    import numpy as np

    from surveillance.engine.onnx_runtime import create_session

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
    from surveillance.engine.detection.onnx_backend import _default_model_path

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


def job_counts() -> dict:
    """What to add to a finished job's history entry; empty when the CPU did it all."""
    done = tasks()
    return {"gpu": done, "gpu_name": card_name()} if done else {}
