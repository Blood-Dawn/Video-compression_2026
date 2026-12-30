"""
tests/engine/test_plate_backend_order.py

Validates _select_backend() in src/surveillance/engine/enhancement/plate_reader.py.

The 2026-05-14 license-cleanup change reordered the OCR backend
preference so EasyOCR is tried before PaddleOCR ("EasyOCR-first").
Regressions here would silently flip the consumer install back to
pulling paddlepaddle, which is the whole reason we made the change.

Strategy: stub each backend's `available` flag so we don't need the
real OCR libs (or model weights) installed in CI. We assert which one
the selector returns under each combination of available backends.

Author: Bloodawn (KheivenD), 2026-05-14.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace
from pathlib import Path

import numpy as np
import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from surveillance.engine.enhancement import enhancer, plate_reader  # noqa: E402
from surveillance.engine.enhancement import plate_backends as plate_backends_mod


# Helpers


def _stub_backend(name: str, available: bool):
    """Build a fake backend that mimics _OcrBackend with controllable state."""
    class _Stub:
        def __init__(self, *args, **kwargs):
            self.name = name
            self.available = available

        def ocr(self, *_a, **_kw):
            return []
    return _Stub


def _patch_all(monkeypatch, *, onnx: bool, easy: bool, paddle: bool, tess: bool):
    """Patch every real backend class with stubs of the given availability."""
    monkeypatch.setattr(plate_backends_mod, "_FastPlateOcrBackend", _stub_backend("onnx-alpr", onnx))
    monkeypatch.setattr(plate_backends_mod, "_EasyOcrBackend", _stub_backend("easyocr", easy))
    monkeypatch.setattr(plate_backends_mod, "_PaddleOcrBackend", _stub_backend("paddleocr", paddle))
    monkeypatch.setattr(plate_backends_mod, "_TesseractBackend", _stub_backend("tesseract", tess))


def _patch_three(monkeypatch, *, easy: bool, paddle: bool, tess: bool):
    """Legacy helper: the ONNX ALPR backend is stubbed UNAVAILABLE so these
    assert the easyocr/paddle/tesseract order exactly as before R4 Phase 5."""
    _patch_all(monkeypatch, onnx=False, easy=easy, paddle=paddle, tess=tess)


# auto mode (the production default)


class TestAutoMode:
    """Order rationale (R4 Phase 5): ONNX ALPR first, then easyocr, paddleocr,
    tesseract."""

    def test_onnx_first_when_available(self, monkeypatch):
        _patch_all(monkeypatch, onnx=True, easy=True, paddle=True, tess=True)
        b = plate_reader._select_backend(prefer="auto")
        assert b.name == "onnx-alpr"

    def test_onnx_unavailable_falls_back_to_easyocr(self, monkeypatch):
        _patch_all(monkeypatch, onnx=False, easy=True, paddle=True, tess=True)
        b = plate_reader._select_backend(prefer="auto")
        assert b.name == "easyocr"

    def test_all_available_picks_easyocr(self, monkeypatch):
        # Legacy: with ONNX stubbed unavailable, easyocr wins the rest.
        _patch_three(monkeypatch, easy=True, paddle=True, tess=True)
        b = plate_reader._select_backend(prefer="auto")
        assert b.name == "easyocr"

    def test_easyocr_unavailable_falls_back_to_paddle(self, monkeypatch):
        _patch_three(monkeypatch, easy=False, paddle=True, tess=True)
        b = plate_reader._select_backend(prefer="auto")
        assert b.name == "paddleocr"

    def test_only_tesseract_available(self, monkeypatch):
        _patch_three(monkeypatch, easy=False, paddle=False, tess=True)
        b = plate_reader._select_backend(prefer="auto")
        assert b.name == "tesseract"

    def test_none_available_returns_noop(self, monkeypatch):
        _patch_three(monkeypatch, easy=False, paddle=False, tess=False)
        b = plate_reader._select_backend(prefer="auto")
        # The fallback no-op is a base _OcrBackend instance with name "noop"
        # or similar. We assert it's at least not one of the three real ones.
        assert getattr(b, "name", None) not in ("easyocr", "paddleocr", "tesseract")
        # And it should not be "available"
        assert not getattr(b, "available", False)


# Explicit prefer overrides auto order


class TestExplicitPrefer:

    def test_prefer_paddle_picks_paddle_even_if_easyocr_available(self, monkeypatch):
        _patch_three(monkeypatch, easy=True, paddle=True, tess=True)
        b = plate_reader._select_backend(prefer="paddleocr")
        assert b.name == "paddleocr"

    def test_prefer_tesseract_picks_tesseract(self, monkeypatch):
        _patch_three(monkeypatch, easy=True, paddle=True, tess=True)
        b = plate_reader._select_backend(prefer="tesseract")
        assert b.name == "tesseract"

    def test_prefer_easyocr_picks_easyocr(self, monkeypatch):
        _patch_three(monkeypatch, easy=True, paddle=True, tess=True)
        b = plate_reader._select_backend(prefer="easyocr")
        assert b.name == "easyocr"

    def test_prefer_onnx_picks_onnx(self, monkeypatch):
        _patch_all(monkeypatch, onnx=True, easy=True, paddle=True, tess=True)
        assert plate_reader._select_backend(prefer="onnx").name == "onnx-alpr"

    def test_prefer_onnx_unavailable_returns_unavailable_stub(self, monkeypatch):
        """Explicit onnx when not installed returns the onnx stub (available
        False) rather than silently switching backends."""
        _patch_all(monkeypatch, onnx=False, easy=True, paddle=True, tess=True)
        b = plate_reader._select_backend(prefer="onnx")
        assert b.name == "onnx-alpr" and not b.available

    def test_prefer_unknown_falls_through_to_noop(self, monkeypatch):
        _patch_three(monkeypatch, easy=False, paddle=False, tess=False)
        b = plate_reader._select_backend(prefer="nonsense")
        assert getattr(b, "name", None) not in ("easyocr", "paddleocr", "tesseract")

    def test_prefer_paddleocr_when_unavailable_returns_unavailable_stub(self, monkeypatch):
        """If user explicitly asks for paddleocr but it isn't installed,
        we should return the paddle stub anyway (so the caller can see
        backend.available is False) rather than silently switching."""
        _patch_three(monkeypatch, easy=True, paddle=False, tess=True)
        b = plate_reader._select_backend(prefer="paddleocr")
        assert b.name == "paddleocr"
        assert not b.available


# Case insensitivity & None handling


class TestArgHandling:

    def test_prefer_uppercase(self, monkeypatch):
        _patch_three(monkeypatch, easy=True, paddle=True, tess=True)
        b = plate_reader._select_backend(prefer="EASYOCR")
        assert b.name == "easyocr"

    def test_prefer_none(self, monkeypatch):
        """prefer=None should default to auto."""
        _patch_three(monkeypatch, easy=True, paddle=True, tess=True)
        b = plate_reader._select_backend(prefer=None)
        assert b.name == "easyocr"

    def test_prefer_empty_string(self, monkeypatch):
        _patch_three(monkeypatch, easy=True, paddle=True, tess=True)
        b = plate_reader._select_backend(prefer="")
        assert b.name == "easyocr"


# use_gpu pass-through


class TestGpuFlag:

    def test_use_gpu_passed_to_backend(self, monkeypatch):
        captured = {}

        class _Stub:
            def __init__(self, use_gpu=False):
                captured["use_gpu"] = use_gpu
                self.name = "easyocr"
                self.available = True

            def ocr(self, *a, **kw): return []

        monkeypatch.setattr(plate_backends_mod, "_FastPlateOcrBackend",
                            _stub_backend("onnx-alpr", False))
        monkeypatch.setattr(plate_backends_mod, "_EasyOcrBackend", _Stub)
        monkeypatch.setattr(plate_backends_mod, "_PaddleOcrBackend",
                            _stub_backend("paddleocr", False))
        monkeypatch.setattr(plate_backends_mod, "_TesseractBackend",
                            _stub_backend("tesseract", False))

        plate_reader._select_backend(prefer="auto", use_gpu=True)
        assert captured.get("use_gpu") is True


# ONNX ALPR adapter (R4 Phase 5) - parses the real API shape via fakes


class TestOnnxAlprAdapter:
    """Cover the _FastPlateOcrBackend adapter without the real package, using
    fakes shaped like fast-plate-ocr / open-image-models return values."""

    class _Pred:
        def __init__(self, plate, char_probs=None):
            self.plate = plate
            self.char_probs = char_probs

    class _FakeRec:
        def __init__(self, preds):
            self._preds = preds
        def run(self, crop, return_confidence=False):
            return list(self._preds)

    class _BBox:
        def __init__(self, x1, y1, x2, y2):
            self.x1, self.y1, self.x2, self.y2 = x1, y1, x2, y2

    class _Det:
        def __init__(self, bbox):
            self.bounding_box = bbox

    def _backend(self, recognizer, detector=None):
        b = plate_reader._FastPlateOcrBackend.__new__(plate_reader._FastPlateOcrBackend)
        b._recognizer = recognizer
        b._detector = detector
        return b

    def test_ocr_whole_frame_when_no_detector(self):
        import numpy as np
        rec = self._FakeRec([self._Pred("ABC123", char_probs=[0.9, 0.8, 0.7, 1.0, 1.0, 1.0])])
        b = self._backend(rec, detector=None)
        out = b.ocr(np.zeros((40, 120, 3), dtype=np.uint8))
        assert len(out) == 1
        text, conf, bbox = out[0]
        assert text == "ABC123"
        assert abs(conf - (0.9 + 0.8 + 0.7 + 1.0 + 1.0 + 1.0) / 6) < 1e-6
        assert bbox == (0, 0, 120, 40)   # whole frame

    def test_confidence_defaults_when_no_char_probs(self):
        import numpy as np
        rec = self._FakeRec([self._Pred("XY9988", char_probs=None)])
        b = self._backend(rec, detector=None)
        _text, conf, _bbox = b.ocr(np.zeros((30, 90, 3), dtype=np.uint8))[0]
        assert conf == plate_reader._FastPlateOcrBackend._NO_PROB_CONFIDENCE

    def test_detector_crops_are_ocred_with_detected_bbox(self):
        import numpy as np
        rec = self._FakeRec([self._Pred("PLATE1", char_probs=[1.0] * 6)])

        class _FakeDet:
            def predict(self, frame):
                return [TestOnnxAlprAdapter._Det(TestOnnxAlprAdapter._BBox(10, 20, 60, 45))]

        b = self._backend(rec, detector=_FakeDet())
        out = b.ocr(np.zeros((100, 200, 3), dtype=np.uint8))
        assert len(out) == 1
        text, _conf, bbox = out[0]
        assert text == "PLATE1"
        assert bbox == (10, 20, 50, 25)   # (x, y, w, h) from the detection

    def test_empty_when_no_recognizer(self):
        import numpy as np
        b = self._backend(recognizer=None)
        assert b.ocr(np.zeros((10, 10, 3), dtype=np.uint8)) == []
        assert b.available is False

    def test_off_frame_detection_is_rejected_not_slivered(self):
        """Review fix: a box fully outside the frame must be DROPPED, not
        clamped to a 1px sliver and OCR'd."""
        import numpy as np
        rec = self._FakeRec([self._Pred("SHOULDNT", char_probs=[1.0] * 8)])

        class _OffFrameDet:
            def predict(self, frame):
                # frame is 100x200; this box is entirely off the right edge.
                return [TestOnnxAlprAdapter._Det(TestOnnxAlprAdapter._BBox(250, 20, 300, 45))]

        b = self._backend(rec, detector=_OffFrameDet())
        # No in-frame detection -> falls back to whole-frame OCR (one result),
        # NOT a sliver crop from the off-frame box.
        out = b.ocr(np.zeros((100, 200, 3), dtype=np.uint8))
        assert len(out) == 1
        _text, _conf, bbox = out[0]
        assert bbox == (0, 0, 200, 100), "off-frame box must be dropped, whole-frame OCR used"

    def test_detector_available_reflects_state(self):
        b = self._backend(recognizer=object(), detector=object())
        assert b.detector_available is True
        b2 = self._backend(recognizer=object(), detector=None)
        assert b2.detector_available is False


def test_status_surfaces_plate_detector(monkeypatch):
    """PlateReader.status() reports plate_detector so OCR-only degradation
    (detector down, e.g. onnxruntime < 1.19.2) is not silent (review fix)."""
    class _OcrOnly:
        name = "onnx-alpr"
        available = True
        detector_available = False
        def ocr(self, *_a, **_k):
            return []
    monkeypatch.setattr(plate_reader, "_select_backend", lambda *a, **k: _OcrOnly())
    reader = plate_reader.PlateReader(enhancer=object())
    st = reader.status()
    assert st["ocr_available"] is True
    assert st["plate_detector"] is False   # detector down is visible


class _OneCharProbs:
    def run(self, crop, return_confidence=False):
        probs = np.array([0.25, 0.75]) if return_confidence else None
        return [SimpleNamespace(plate="ABC1234", char_probs=probs)]


def test_real_character_probabilities_are_asked_for():
    backend = object.__new__(plate_reader._FastPlateOcrBackend)
    backend._recognizer, backend._detector = _OneCharProbs(), None
    frame = np.zeros((10, 20, 3), dtype=np.uint8)
    assert backend.ocr(frame)[0][1] == 0.5


def test_a_picture_without_a_plate_can_be_left_unread():
    backend = object.__new__(plate_reader._FastPlateOcrBackend)
    backend._recognizer, backend._detector = _OneCharProbs(), None
    frame = np.zeros((10, 20, 3), dtype=np.uint8)
    assert backend.ocr(frame, whole_if_no_plate=False) == []


def test_empty_slots_do_not_raise_the_confidence():
    backend = object.__new__(plate_reader._FastPlateOcrBackend)
    pred = SimpleNamespace(plate="AB", char_probs=np.array([0.5, 0.5, 1.0, 1.0]))
    assert backend._confidence(pred) == 0.5


@pytest.mark.parametrize("bundled", [True, False])
def test_shipped_model_files_are_used_instead_of_a_download(monkeypatch, tmp_path, bundled):
    cls = plate_reader._FastPlateOcrBackend
    if bundled:
        (tmp_path / "plates").mkdir()
        for name in (*cls._OCR_FILES, cls._DET_FILE):
            (tmp_path / "plates" / name).write_bytes(b"x")
    calls = []
    monkeypatch.setattr(enhancer, "_DEFAULT_MODELS_DIR", tmp_path)
    monkeypatch.setitem(sys.modules, "fast_plate_ocr", SimpleNamespace(
        LicensePlateRecognizer=lambda *a, **kw: calls.append((a, kw))))
    monkeypatch.setitem(sys.modules, "open_image_models", SimpleNamespace(
        LicensePlateDetector=lambda *a, **kw: calls.append((a, kw)),
        create_detector=lambda *a, **kw: calls.append((a, kw))))

    cls()

    (ocr_args, ocr_kw), (det_args, _) = calls
    if bundled:
        assert ocr_kw["onnx_model_path"] == tmp_path / "plates" / cls._OCR_FILES[0]
        assert det_args == (tmp_path / "plates" / cls._DET_FILE,)
    else:
        assert ocr_args == (cls._OCR_MODEL,)
        assert det_args == (cls._DET_MODEL,)
