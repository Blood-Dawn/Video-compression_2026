"""
Run an ONNX model on the graphics card when there is one, on the CPU when not.

Which GPUs work depends on the ONNX Runtime package installed:

    onnxruntime-directml   any DirectX 12 card (NVIDIA, AMD, Intel). The
                           default on 64-bit Windows, installer included.
    onnxruntime-gpu        NVIDIA with the CUDA libraries, if a user installs it.
    onnxruntime            CPU. The default everywhere else.

Set SVCS_DEVICE=cpu to keep every model on the CPU. On a PC with two cards,
SVCS_GPU_ID picks one (0 is the card Windows lists first).
"""
from __future__ import annotations

import logging
import os
import threading
from contextlib import nullcontext
from pathlib import Path

from surveillance.engine import gpu_use
from surveillance.engine.onnx_directml_fix import vector_weights_as_columns

log = logging.getLogger(__name__)

_CPU = "CPUExecutionProvider"
_CUDA = "CUDAExecutionProvider"
_DIRECTML = "DmlExecutionProvider"

# One DirectML call at a time in the whole process. The docs only require it per
# session, but two sessions running together also fail on a real card
# (DmlCommandRecorder, "Unspecified error").
_directml_lock = threading.Lock()


def _for_directml(path: str):
    """The model to hand DirectML: the file, or a corrected copy in memory."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return path  # let ONNX Runtime report the missing file
    return vector_weights_as_columns(data) or path


def gpu_provider(device: str = "auto") -> str | None:
    """The GPU provider a new model would use, or None for the CPU."""
    if "cpu" in (os.environ.get("SVCS_DEVICE", "").strip().lower(), device):
        return None
    import onnxruntime as ort
    available = ort.get_available_providers()
    return next((p for p in (_CUDA, _DIRECTML) if p in available), None)


class Model:
    """An InferenceSession that falls back to the CPU if the GPU lets it down.

    Offers the parts of ``InferenceSession`` the app uses.
    """

    def __init__(self, path, device: str = "auto", options=None):
        import onnxruntime as ort
        self._path = str(path)
        self._task = (gpu_use.SHARPENING if "esr" in Path(self._path).name.lower()
                      else gpu_use.DETECTION)
        self._options = options
        self._session = None
        provider = gpu_provider(device)
        if provider:
            try:
                # Loading a model talks to the card too.
                with _directml_lock if provider == _DIRECTML else nullcontext():
                    self._session = self._open(ort, provider)
            except Exception as exc:  # noqa: BLE001 - drivers fail in many ways; the CPU still works
                log.warning("%s will not start for %s (%s); using the CPU.", provider, self._path, exc)
        if self._session is None:
            self._session = self._open(ort, None)

    def _open(self, ort, provider: str | None):
        options = self._options
        source = self._path
        providers: list = [_CPU]
        if provider:
            providers.insert(0, (provider, {"device_id": gpu_use.gpu_id()}))
        if provider == _DIRECTML:
            # DirectML rejects a session with either of these left on.
            options = options or ort.SessionOptions()
            options.enable_mem_pattern = False
            options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            source = _for_directml(self._path)
        return ort.InferenceSession(source, options, providers=providers)

    def get_providers(self) -> list[str]:
        return self._session.get_providers()

    def get_inputs(self):
        return self._session.get_inputs()

    def get_outputs(self):
        return self._session.get_outputs()

    def run(self, outputs, feeds):
        session = self._session
        first = session.get_providers()[0]
        with _directml_lock if first == _DIRECTML else nullcontext():
            try:
                result = session.run(outputs, feeds)
                if first != _CPU:
                    gpu_use.note(self._task)
                return result
            except Exception as exc:
                if first == _CPU:
                    raise
                import onnxruntime as ort
                fallback = self._open(ort, None)
                # If the CPU fails too, the input was at fault, not the card.
                result = fallback.run(outputs, feeds)
                log.warning("The GPU failed on %s (%s); using the CPU from here on.",
                            self._path, exc)
                self._session = fallback
                return result


def create_session(path, device: str = "auto", options=None) -> Model:
    """Load a model on the best device available."""
    return Model(path, device, options)
