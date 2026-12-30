"""
License-plate enhancement and its benchmark.
Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - blueprints).
"""

import threading
from pathlib import Path
from flask import Blueprint, jsonify, request

from surveillance.server.logging_setup import log
from surveillance.server.security.auth import password_only
from surveillance.server.security.path_safety import allowed_media_roots, is_path_allowed

plates_bp = Blueprint("plates", __name__)

# OCR and super resolution run in the request thread and can take minutes, so
# only one runs at a time and the frame counts are capped.
_HEAVY_SLOT = threading.BoundedSemaphore(1)
_MAX_FRAMES_CAP = 300


def _clamp(value, lo, hi):
    return max(lo, min(hi, value))


def _media_file_or_error(file_path: str):
    """Return (Path, None) for a file inside the media folders, else (None, response).

    Missing and outside-the-roots get the same answer, so the route is not a
    probe for which files exist on the host.
    """
    src = Path(file_path)
    if not is_path_allowed(src, allowed_media_roots()) or not src.is_file():
        return None, (jsonify({"error": f"No such video in your media folders: {file_path}"}), 404)
    return src.resolve(), None


def _import_plate_reader():
    """Lazy import so module loading doesn't pull torch / paddle at startup."""
    from surveillance.engine.enhancement.plate_reader import PlateReader  # type: ignore
    return PlateReader


_status_reader = None
_status_lock = threading.Lock()


def _reader_for_status():
    """One shared PlateReader for status checks.

    Constructing a PlateReader builds the OCR backend (ONNX sessions, or torch
    models), and the GUI asks for status on every page load. A reader whose OCR
    backend is missing is rebuilt next time, since that build loads nothing and
    an install may have finished.
    """
    global _status_reader
    reader_cls = _import_plate_reader()
    with _status_lock:
        if (type(_status_reader) is not reader_cls
                or not getattr(_status_reader, "ocr_available", False)):
            _status_reader = reader_cls()
        return _status_reader


def _forget_readers() -> None:
    """Drop the shared readers so the next read uses the chosen model."""
    global _status_reader
    from surveillance.server.services import known_vehicles
    with _status_lock:
        _status_reader = None
    known_vehicles.forget_reader()


def _model_choice_body():
    from surveillance.engine.enhancement import plate_models
    return jsonify({"model": plate_models.selected(),
                    "trained_installed": plate_models.rodosol_files() is not None,
                    "credit": plate_models.CREDIT})


@plates_bp.route("/api/enhance/plates/model")
def api_plate_model():
    """Which plate reader model is chosen."""
    return _model_choice_body()


@plates_bp.route("/api/enhance/plates/model", methods=["POST"])
@password_only
def api_plate_model_save():
    """Choose the plate reader model. Body: {"model": "general" | "rodosol"}."""
    from surveillance.engine.enhancement import plate_models
    body = request.get_json(silent=True)
    choice = body.get("model") if isinstance(body, dict) else None
    if choice not in plate_models.CHOICES:
        return jsonify({"error": "model must be 'general' or 'rodosol'"}), 400
    if choice == plate_models.RODOSOL and plate_models.rodosol_files() is None:
        return jsonify({"error": "The Brazilian plate model is not installed"}), 409
    try:
        plate_models.select(choice)
    except OSError as exc:
        log.warning("Plate model choice not saved: %s", exc)
        return jsonify({"error": "The choice could not be saved"}), 500
    _forget_readers()
    return _model_choice_body()


@plates_bp.route("/api/enhance/plates/status")
def api_plate_reader_status():
    """Return install/availability info for the plate-reader UI.

    The GUI calls this on page load to decide whether to enable the
    "Read Plates" button or show a "OCR backend not installed" hint.
    """
    try:
        return jsonify(_reader_for_status().status())
    except Exception as exc:  # noqa: BLE001
        log.warning("Plate reader status check failed: %s", exc)
        return jsonify({
            "ocr_backend":   "none",
            "ocr_available": False,
            "sr_backend":    "unknown",
            "sr_available":  False,
            "sr_scale":      4,
            "device_request":"auto",
            "error":         "plate reader unavailable",
        })


def _import_enhancement_benchmark():
    """Lazy import the benchmark - keeps app startup light."""
    from surveillance.engine.enhancement.enhancement_benchmark import benchmark_enhancement  # type: ignore
    return benchmark_enhancement


@plates_bp.route("/api/enhance/benchmark", methods=["POST"])
def api_enhance_benchmark():
    """Compare no-SR vs full-frame-SR vs ROI-only-SR on a saved segment.

    POST body (JSON):
        file_path             - absolute path to a .mp4 segment (required)
        roi_box               - [x, y, w, h] ROI in original frame coords (required)
        sample_every_n_frames - stride between sampled frames (default 5)
        max_frames            - cap on total frames sampled (default 20)
        sr_scale              - 2 or 4 (default 4)
        run_ocr               - also report OCR confidence per variant (default false)
        ocr_backend           - "auto" | "paddleocr" | "easyocr" (default auto)
        device                - "cuda" | "mps" | "cpu" | null (auto)

    Returns the full ``BenchmarkResult`` JSON: per-variant sharpness /
    PSNR / SSIM / OCR confidence, deltas, and a plain-English verdict.

    Author: Bloodawn (KheivenD), 2026-05-02
    """
    data = request.get_json(force=True) or {}
    file_path = str(data.get("file_path", "")).strip()
    if not file_path:
        return jsonify({"error": "file_path is required"}), 400

    roi_raw = data.get("roi_box")
    if not roi_raw or not isinstance(roi_raw, list) or len(roi_raw) != 4:
        return jsonify({"error": "roi_box must be a 4-element [x, y, w, h] list"}), 400
    try:
        roi_box = tuple(int(v) for v in roi_raw)
    except (TypeError, ValueError):
        return jsonify({"error": "roi_box values must be integers"}), 400

    src, err = _media_file_or_error(file_path)
    if err:
        return err
    if src.suffix.lower() == ".enc":
        return jsonify({"error": "Decrypt the segment first; benchmark needs plaintext"}), 400
    try:
        stride = _clamp(int(data.get("sample_every_n_frames", 5)), 1, 1000)
        max_frames = _clamp(int(data.get("max_frames", 20)), 1, _MAX_FRAMES_CAP)
        sr_scale = int(data.get("sr_scale", 4))
    except (TypeError, ValueError) as exc:
        return jsonify({"error": f"Invalid numeric parameter: {exc}"}), 400
    if sr_scale not in (2, 4):
        return jsonify({"error": "sr_scale must be 2 or 4"}), 400

    if not _HEAVY_SLOT.acquire(blocking=False):
        return jsonify({"error": "Another plate or benchmark job is running; try again shortly."}), 429
    try:
        benchmark_enhancement = _import_enhancement_benchmark()
        result = benchmark_enhancement(
            src,
            roi_box=roi_box,
            sample_every_n_frames=stride,
            max_frames=max_frames,
            sr_scale=sr_scale,
            run_ocr=bool(data.get("run_ocr", False)),
            ocr_backend=str(data.get("ocr_backend", "auto")),
            device=data.get("device") or None,
        )
    except Exception as exc:  # noqa: BLE001
        log.error("Enhancement benchmark failed on %s: %s", file_path, exc, exc_info=True)
        return jsonify({"error": "Benchmark failed, see the server log"}), 500
    finally:
        _HEAVY_SLOT.release()

    return jsonify(result.to_dict())


@plates_bp.route("/api/enhance/plates", methods=["POST"])
def api_plate_reader():
    """Run the plate reader on a saved segment.

    POST body (JSON):
        file_path             - absolute path to a .mp4/.avi/.mov clip (required)
        sample_every_n_frames - stride between sampled frames (default 5)
        max_frames            - cap on total frames sampled (default 60)
        roi_boxes             - optional list of [x, y, w, h] crops to focus on
        min_consensus_votes   - minimum agreeing-frame count (default 1)
        min_ocr_confidence    - per-frame OCR confidence floor (default 0.4)
        device                - "cuda" | "mps" | "cpu" | null (auto)
        ocr_backend           - "auto" | "paddleocr" | "easyocr" (default auto)

    Returns the full ``PlateReadResult`` as JSON, including a ``best_read``
    string (or null) and per-candidate ``verdict`` flags so the operator can
    see which reads are trustworthy.

    Author: Bloodawn (KheivenD)
    """
    data = request.get_json(force=True) or {}
    file_path = str(data.get("file_path", "")).strip()
    if not file_path:
        return jsonify({"error": "file_path is required"}), 400

    src, err = _media_file_or_error(file_path)
    if err:
        return err
    if src.suffix.lower() == ".enc":
        return jsonify({"error": "Decrypt the segment first; this endpoint does not handle .enc files"}), 400

    try:
        sample_every  = _clamp(int(data.get("sample_every_n_frames", 5)), 1, 1000)
        max_frames    = _clamp(int(data.get("max_frames", 60)), 1, _MAX_FRAMES_CAP)
        consensus_min = int(data.get("min_consensus_votes", 1))
        min_conf      = float(data.get("min_ocr_confidence", 0.40))
    except (TypeError, ValueError) as exc:
        return jsonify({"error": f"Invalid numeric parameter: {exc}"}), 400

    roi_raw = data.get("roi_boxes")
    roi_boxes = None
    if isinstance(roi_raw, list) and roi_raw:
        try:
            roi_boxes = [tuple(int(v) for v in r) for r in roi_raw]
        except (TypeError, ValueError):
            return jsonify({"error": "roi_boxes must be a list of [x, y, w, h] integers"}), 400

    device       = data.get("device") or None
    ocr_backend  = str(data.get("ocr_backend", "auto"))

    if not _HEAVY_SLOT.acquire(blocking=False):
        return jsonify({"error": "Another plate or benchmark job is running; try again shortly."}), 429
    try:
        PlateReader = _import_plate_reader()
        reader = PlateReader(
            ocr_backend=ocr_backend,
            device=device,
            min_ocr_confidence=min_conf,
        )
        result = reader.read_plates_from_video(
            src,
            sample_every_n_frames=sample_every,
            max_frames=max_frames,
            roi_boxes=roi_boxes,
            min_consensus_votes=consensus_min,
        )
    except Exception as exc:  # noqa: BLE001
        log.error("Plate reader failed on %s: %s", file_path, exc, exc_info=True)
        return jsonify({"error": "Plate reader failed, see the server log"}), 500
    finally:
        _HEAVY_SLOT.release()

    return jsonify(result.to_dict())
