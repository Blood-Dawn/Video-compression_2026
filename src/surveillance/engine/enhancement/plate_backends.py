"""The OCR engines that can read a plate crop, and picking one.

One reason to change: an OCR library.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import cv2
import numpy as np

from surveillance.engine.enhancement import plate_models


log = logging.getLogger("surveillance.engine.enhancement.plate_reader")


class _OcrBackend:
    """Tiny adapter so the PlateReader doesn't care which OCR engine ran.

    Each backend exposes ``ocr(bgr_image) -> list[(text, confidence, bbox)]``.
    bbox is (x, y, w, h) in the input image's coordinates. Confidence is in
    [0, 1] regardless of the underlying engine's native scale.

    Author: Bloodawn (KheivenD)
    """

    name = "none"

    def ocr(self, frame: np.ndarray) -> list[tuple[str, float, tuple[int, int, int, int]]]:
        raise NotImplementedError

    @property
    def available(self) -> bool:
        return False


class _FastPlateOcrBackend(_OcrBackend):
    """ONNX ALPR (MIT) - the recommended backend (R4 Phase 5).

    fast-plate-ocr (ONNX OCR) plus, when available, open-image-models (YOLOv9
    ONNX plate detection). Both are MIT-licensed, torch-free, and run on ONNX
    Runtime (already a core SVCS dependency). Crucially, unlike EasyOCR they do
    NOT need to pull opencv-python-headless at RUNTIME - a plain ``import cv2``
    is satisfied by the core opencv-contrib-python. So this backend installs and
    runs in the SAME environment as core (validated: docs/PLATES-VALIDATION.md),
    fixing the separate-venv problem that made [plates] painful to ship.

    Install recipe (into the core env, no headless clobber):
        pip install --no-deps fast-plate-ocr open-image-models
        pip install rich          # the only runtime dep beyond SVCS core

    ocr(frame): if the detector is available, it finds plate boxes in the frame,
    crops each, and OCRs the crop; otherwise it OCRs the whole input (which works
    when the pipeline already passed a plate/vehicle ROI crop - it always can).
    """

    name = "onnx-alpr"

    # Global models, small enough for a CPU. On 800 RodoSol-ALPR pictures the
    # v2 reader and the 608 pixel detector read 79% of plates, against 61% for
    # the tiny v1 pair before them (scripts/dev/eval_plates.py). Most of that is
    # small two line plates the tiny detector missed. The stand-in confidence is
    # only for a model that gives no per-character probabilities.
    _OCR_MODEL = "cct-s-v2-global-model"
    _DET_MODEL = "yolo-v9-s-608-license-plate-end2end"
    _NO_PROB_CONFIDENCE = 0.80
    # The files the Windows build puts in models/plates (installer/build.ps1),
    # so the installed app reads plates with no download. Without them the
    # libraries fetch their own copy on first use.
    _OCR_FILES = ("cct_s_v2_global.onnx", "cct_s_v2_global_plate_config.yaml")
    _DET_FILE = "yolo-v9-s-608-license-plates-end2end.onnx"
    # A model trained on this computer (its .onnx file and plate config), used
    # instead of the ones above and of the model chosen in Tools.
    _LOCAL_OCR_ENV = ("SVCS_PLATE_OCR_MODEL", "SVCS_PLATE_OCR_CONFIG")

    def __init__(self, use_gpu: bool = False) -> None:
        self._recognizer = None
        self._detector = None
        self.model_choice = plate_models.GENERAL
        try:
            from fast_plate_ocr import LicensePlateRecognizer  # type: ignore
        except ImportError:
            return  # backend simply unavailable; pipeline degrades gracefully
        from surveillance.engine.enhancement.enhancer import _DEFAULT_MODELS_DIR
        models = _DEFAULT_MODELS_DIR / "plates"
        # Both plate models stay on the CPU. They are small (a few ms each), and
        # the libraries would otherwise put them on the GPU outside the lock in
        # engine/onnx_runtime.py, which crashes DirectML.
        cpu = ["CPUExecutionProvider"]
        try:
            model, config = self._ocr_files(models)
            if model.is_file() and config.is_file():
                self._recognizer = LicensePlateRecognizer(
                    onnx_model_path=model, plate_config_path=config, providers=cpu)
            else:
                self._recognizer = LicensePlateRecognizer(self._OCR_MODEL, providers=cpu)
        except Exception as exc:  # noqa: BLE001 - model download / init can throw
            log.warning("fast-plate-ocr init failed: %s.", exc)
            self._recognizer = None
            return
        # Detection is optional: without it we OCR the ROI/frame we are given.
        try:
            detector_file = models / self._DET_FILE
            if detector_file.is_file():
                from open_image_models import create_detector  # type: ignore
                self._detector = create_detector(
                    detector_file, backend="yolo_v9",
                    class_labels=("License Plate",), conf_thresh=0.25, providers=cpu)
            else:
                from open_image_models import LicensePlateDetector  # type: ignore
                self._detector = LicensePlateDetector(self._DET_MODEL, providers=cpu)
        except Exception as exc:  # noqa: BLE001
            log.info("open-image-models detector unavailable (%s); OCR-only mode.", exc)
            self._detector = None

    def _ocr_files(self, models: Path) -> tuple[Path, Path]:
        """The reader to load: a local model, the chosen one, or the default."""
        local = [Path(os.environ[name]) for name in self._LOCAL_OCR_ENV
                 if os.environ.get(name)]
        if len(local) == 2 and all(path.is_file() for path in local):
            self.model_choice = "local"
            return local[0], local[1]
        if local:
            log.warning("Ignoring the local plate model: set both %s and %s "
                        "to existing files.", *self._LOCAL_OCR_ENV)
        chosen = plate_models.chosen_files()
        if chosen:
            self.model_choice = plate_models.RODOSOL
            return chosen
        model, config = (models / name for name in self._OCR_FILES)
        return model, config

    @property
    def available(self) -> bool:
        return self._recognizer is not None

    @property
    def detector_available(self) -> bool:
        """True when the plate DETECTOR loaded (not just OCR-only mode).

        The detector needs onnxruntime >= 1.19.2 (open-image-models' floor,
        higher than SVCS core's >= 1.16.0). If it fails to load, OCR still runs
        on the whole ROI/frame but plate detection is off - surfaced via the
        GUI status so this degradation is not silent (R4 Phase 5 review fix).
        """
        return self._detector is not None

    def _confidence(self, pred) -> float:
        """Derive a [0,1] confidence from a PlatePrediction's char_probs."""
        probs = getattr(pred, "char_probs", None)
        try:
            # A NumPy array has no truth value, so test for None by name. There
            # is one value per slot, and the empty slots after the last
            # character score near 1, so only the characters are averaged.
            text = getattr(pred, "plate", None) or ""
            vals = [float(p) for p in ([] if probs is None else probs[:len(text) or None])
                    if p is not None]
            if vals:
                return max(0.0, min(1.0, sum(vals) / len(vals)))
        except (TypeError, ValueError):
            pass
        return self._NO_PROB_CONFIDENCE

    def _detect_boxes(self, frame: np.ndarray) -> list[tuple[int, int, int, int]]:
        """Plate boxes (x, y, w, h) from the detector, or [] if unavailable."""
        if self._detector is None:
            return []
        try:
            dets = self._detector.predict(frame) or []
        except Exception as exc:  # noqa: BLE001
            log.debug("plate detector.predict raised %s; skipping detection", exc)
            return []
        boxes: list[tuple[int, int, int, int]] = []
        h, w = frame.shape[:2]
        for d in dets:
            bb = getattr(d, "bounding_box", None)
            if bb is None:
                bb = getattr(d, "bbox", None)
            if bb is None:
                continue
            coords = self._bbox_coords(bb)
            if coords is None:
                continue
            x1, y1, x2, y2 = coords
            # Reject a box that lies fully outside the frame BEFORE clamping,
            # so an off-frame detection is dropped rather than clamped to a 1px
            # sliver (review fix). Then clamp the remainder into bounds.
            if x1 >= w or y1 >= h or x2 <= 0 or y2 <= 0:
                continue
            x1 = max(0, min(w, x1)); x2 = max(0, min(w, x2))
            y1 = max(0, min(h, y1)); y2 = max(0, min(h, y2))
            if x2 > x1 and y2 > y1:
                boxes.append((x1, y1, x2 - x1, y2 - y1))
        return boxes

    @staticmethod
    def _bbox_coords(bb):
        """(x1, y1, x2, y2) ints from an attribute-style OR sequence-style bbox."""
        # Attribute style (open-image-models BoundingBox: .x1/.y1/.x2/.y2).
        if all(hasattr(bb, a) for a in ("x1", "y1", "x2", "y2")):
            try:
                return (int(bb.x1), int(bb.y1), int(bb.x2), int(bb.y2))
            except (TypeError, ValueError):
                return None
        # Sequence style ([x1, y1, x2, y2]).
        try:
            return (int(bb[0]), int(bb[1]), int(bb[2]), int(bb[3]))
        except (TypeError, IndexError, ValueError):
            return None

    def _read_crop(self, crop: np.ndarray):
        try:
            # The library takes arrays as they are, and OpenCV pictures are BGR.
            mode = getattr(getattr(self._recognizer, "config", None),
                           "image_color_mode", None)
            if mode and crop.ndim == 3:
                crop = cv2.cvtColor(
                    crop, cv2.COLOR_BGR2GRAY if mode == "grayscale" else cv2.COLOR_BGR2RGB)
            # Without return_confidence the library leaves char_probs empty and
            # every read would score the same stand-in value.
            return self._recognizer.run(crop, return_confidence=True) or []
        except Exception as exc:  # noqa: BLE001
            log.debug("fast-plate-ocr run raised %s; skipping crop", exc)
            return []

    def ocr(self, frame: np.ndarray, whole_if_no_plate: bool = True
            ) -> list[tuple[str, float, tuple[int, int, int, int]]]:
        if self._recognizer is None:
            return []
        results: list[tuple[str, float, tuple[int, int, int, int]]] = []
        boxes = self._detect_boxes(frame)
        if boxes:
            for (x, y, bw, bh) in boxes:
                crop = frame[y:y + bh, x:x + bw]
                if crop.size == 0:
                    continue
                for pred in self._read_crop(crop):
                    text = getattr(pred, "plate", None)
                    if text:
                        results.append((str(text), self._confidence(pred), (x, y, bw, bh)))
        elif whole_if_no_plate:
            # No detector (or nothing detected): OCR the whole input as a crop.
            h, w = frame.shape[:2]
            for pred in self._read_crop(frame):
                text = getattr(pred, "plate", None)
                if text:
                    results.append((str(text), self._confidence(pred), (0, 0, w, h)))
        return results


class _PaddleOcrBackend(_OcrBackend):
    """PaddleOCR PP-OCRv4 (Apache-2.0) - optional secondary backend.

    Used to be the primary backend up through May 2026, demoted as part
    of the v2 productization to keep the default install small. Still
    fully supported at runtime; install with `pip install paddleocr
    paddlepaddle` if you want the dedicated license-plate model.
    """

    name = "paddleocr"

    def __init__(self, use_gpu: bool = False) -> None:
        try:
            from paddleocr import PaddleOCR  # type: ignore
        except ImportError:
            self._engine = None
            return

        try:
            # use_angle_cls helps with rotated plates; lang='en' is the
            # smallest English-only model. det+rec=True gives both stages.
            self._engine = PaddleOCR(
                use_angle_cls=True,
                lang="en",
                use_gpu=use_gpu,
                show_log=False,
            )
        except Exception as exc:  # noqa: BLE001 - paddle's init can throw anything
            log.warning("PaddleOCR initialisation failed: %s. Falling back.", exc)
            self._engine = None

    @property
    def available(self) -> bool:
        return self._engine is not None

    def ocr(self, frame: np.ndarray) -> list[tuple[str, float, tuple[int, int, int, int]]]:
        if self._engine is None:
            return []
        try:
            raw = self._engine.ocr(frame, cls=True)
        except Exception as exc:  # noqa: BLE001
            log.debug("PaddleOCR.ocr raised %s; skipping frame", exc)
            return []

        # PaddleOCR returns nested lists: [[ [points, (text, score)], ... ]]
        results: list[tuple[str, float, tuple[int, int, int, int]]] = []
        if not raw:
            return results
        page = raw[0] if isinstance(raw[0], list) else raw
        for item in page or []:
            try:
                points, (text, score) = item
                xs = [int(p[0]) for p in points]
                ys = [int(p[1]) for p in points]
                bbox = (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
                results.append((str(text), float(score), bbox))
            except (TypeError, ValueError, IndexError):
                continue  # malformed entry from the engine; skip it
        return results


class _EasyOcrBackend(_OcrBackend):
    """EasyOCR (Apache-2.0) - fallback when PaddleOCR can't install."""

    name = "easyocr"

    def __init__(self, use_gpu: bool = False) -> None:
        try:
            import easyocr  # type: ignore
        except ImportError:
            self._reader = None
            return
        try:
            self._reader = easyocr.Reader(["en"], gpu=use_gpu, verbose=False)
        except Exception as exc:  # noqa: BLE001
            log.warning("EasyOCR initialisation failed: %s.", exc)
            self._reader = None

    @property
    def available(self) -> bool:
        return self._reader is not None

    def ocr(self, frame: np.ndarray) -> list[tuple[str, float, tuple[int, int, int, int]]]:
        if self._reader is None:
            return []
        try:
            raw = self._reader.readtext(frame)
        except Exception as exc:  # noqa: BLE001
            log.debug("EasyOCR.readtext raised %s; skipping frame", exc)
            return []

        results: list[tuple[str, float, tuple[int, int, int, int]]] = []
        for entry in raw:
            try:
                points, text, score = entry
                xs = [int(p[0]) for p in points]
                ys = [int(p[1]) for p in points]
                bbox = (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
                results.append((str(text), float(score), bbox))
            except (TypeError, ValueError, IndexError):
                continue  # malformed entry from the engine; skip it
        return results


class _TesseractBackend(_OcrBackend):
    """Tesseract via pytesseract (Apache-2.0) - lightweight CPU fallback.

    Slower per-call than PaddleOCR / EasyOCR but ships in apt and Homebrew
    out of the box, so it's the right choice when the user can't install
    the bigger ML stacks. Plate accuracy is lower than PaddleOCR's
    dedicated plate model, but on clear high-contrast plates it gets the
    job done.

    Author: Bloodawn (KheivenD), 2026-05-03 (added during enhancement test).
    """

    name = "tesseract"

    def __init__(self, use_gpu: bool = False) -> None:  # noqa: ARG002
        try:
            import pytesseract  # type: ignore
            self._pyt = pytesseract
            # Confidence sanity check: if the binary isn't installed we
            # mark ourselves unavailable rather than crashing later.
            self._pyt.get_tesseract_version()
            self._available = True
        except Exception:  # noqa: BLE001
            self._pyt = None
            self._available = False

    @property
    def available(self) -> bool:
        return self._available

    def ocr(self, frame: np.ndarray) -> list[tuple[str, float, tuple[int, int, int, int]]]:
        if not self._available:
            return []
        try:
            data = self._pyt.image_to_data(
                frame, output_type=self._pyt.Output.DICT,
                config="--psm 7 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
            )
        except Exception:  # noqa: BLE001
            return []

        out: list[tuple[str, float, tuple[int, int, int, int]]] = []
        for i, txt in enumerate(data.get("text", [])):
            txt = (txt or "").strip()
            if not txt:
                continue
            try:
                conf = float(data["conf"][i]) / 100.0
            except (KeyError, ValueError, TypeError):
                conf = 0.0
            conf = max(conf, 0.0)  # tesseract reports -1 for non-text boxes
            try:
                x = int(data["left"][i]); y = int(data["top"][i])
                w = int(data["width"][i]); h = int(data["height"][i])
            except (KeyError, ValueError, TypeError):
                x = y = w = h = 0
            out.append((txt, conf, (x, y, w, h)))
        return out


def _select_backend(prefer: str = "auto", use_gpu: bool = False) -> _OcrBackend:
    """Pick the strongest available OCR backend.

    ``prefer`` is one of "auto", "onnx", "easyocr", "paddleocr", "tesseract".
    With "auto" we try the ONNX ALPR stack FIRST (R4 Phase 5): fast-plate-ocr +
    open-image-models are MIT, torch-free, run on the core ONNX Runtime, and -
    unlike EasyOCR - install into the SAME environment as opencv-contrib-python
    (no opencv-python-headless clobber; see docs/PLATES-VALIDATION.md). Then
    EasyOCR (legacy, needs a separate venv), then PaddleOCR if installed
    manually, then Tesseract. If none is installed we return a no-op backend so
    the rest of the pipeline still runs.

    Order rationale: the ONNX stack is the recommended ship for a single CPU
    exe. EasyOCR/PaddleOCR remain supported for existing separate-env installs.

    Author: Bloodawn (KheivenD); R4 Phase 5 (2026-07-04) - ONNX ALPR first.
    """
    prefer = (prefer or "auto").lower()
    if prefer in ("onnx", "onnx-alpr", "fast-plate-ocr", "auto"):
        b = _FastPlateOcrBackend(use_gpu=use_gpu)
        if b.available:
            return b
        if prefer != "auto":
            return b
    if prefer in ("easyocr", "auto"):
        b = _EasyOcrBackend(use_gpu=use_gpu)
        if b.available:
            return b
        if prefer == "easyocr":
            return b
    if prefer in ("paddleocr", "auto"):
        b = _PaddleOcrBackend(use_gpu=use_gpu)
        if b.available:
            return b
        if prefer == "paddleocr":
            return b
    if prefer in ("tesseract", "auto"):
        b = _TesseractBackend(use_gpu=use_gpu)
        if b.available:
            return b
        if prefer == "tesseract":
            return b
    return _OcrBackend()
