"""Building the optional detector and enhancer for a run.

One reason to change: how those parts are configured.
"""

import logging
import os

from surveillance.engine.enhancement.enhancer import Enhancer
from surveillance.engine.detection.object_filter import ObjectFilter


log = logging.getLogger("surveillance.engine.pipeline.pipeline")


def _yolo_model_available() -> bool:
    """True when yolov8n.onnx is where the ONNX detector looks for it.

    SVCS_NO_AUTO_YOLO=1 turns the automatic choice off (the test suite sets it
    so results do not depend on whether the model file happens to be present).
    """
    if os.environ.get("SVCS_NO_AUTO_YOLO") == "1":
        return False
    try:
        from surveillance.engine.detection.onnx_backend import _default_model_path
        return _default_model_path().is_file()
    except Exception:  # noqa: BLE001 - no detector means MOG2 only
        return False


def _min_motion_area(mode: str, frame_w: int, frame_h: int) -> int:
    """Smallest moving blob, in pixels, that gets a box.

    Modes 2 and 3 blank everything outside the boxes, so there a blob that is
    too small is an object lost from the recording: the minimum follows the
    frame size, from 100 px up to the 500 px the other modes use.
    """
    if mode not in ("mode2", "mode3"):
        return 500
    return min(500, max(100, int(frame_w * frame_h * 0.0003)))


def _build_object_filter(object_filter, confidence, use_pose, pose_confidence,
                         context_pad=0.0):
    """Create the YOLO object filter, or None when it is switched off."""
    if object_filter is None:
        # Auto: classify with YOLO whenever the model shipped, so every run
        # (Start, Auto-compress, Demo) labels people and vehicles for search.
        object_filter = _yolo_model_available()
    if not object_filter:
        return None
    obj_filter = ObjectFilter(
        confidence=confidence, device="auto",
        use_pose=use_pose, pose_confidence=pose_confidence,
        context_pad=context_pad,
    )
    if obj_filter.active:
        log.info(
            "ObjectFilter active (YOLOv8-nano, conf=%.2f). "
            "Leaves/shadows/false MOG2 detections will be discarded.",
            confidence,
        )
    else:
        log.warning(
            "ObjectFilter requested but ultralytics not available. "
            "running in pass-through mode (all boxes kept)."
        )
    return obj_filter


def _build_enhancer(scale, device, model, every_n, max_roi_px, upscale_output):
    """Create the Enhancer and warn when the requested model is not active."""
    # model is the user's explicit pick among the real backends plus bicubic.
    # "bicubic" means bicubic-only (use_nn=False skips loading any model at
    # all). Any other value asks for real AI upscaling; Enhancer still falls
    # back to bicubic if that model's package or weights are missing, and we
    # say so here instead of only logging it as an INFO aside.
    enhancer = Enhancer(
        scale=scale,
        device=None if device == "auto" else device,
        use_nn=(model != "bicubic"),
        model=model,
    )
    if model != "bicubic" and enhancer.backend == "bicubic":
        script = ("export_onnx_models.py realesr-general"
                  if model == "realesrgan_onnx" else "download_enhance_models.py")
        log.warning(
            "%s was requested but is not active (its package/model "
            "weights are missing). This run is using plain bicubic "
            "upscaling instead - run scripts/release/%s "
            "to install the real thing.",
            model, script,
        )
    log.info(
        "Enhancement enabled (backend=%s, scale=%d, every_n=%d, max_roi=%dpx, upscale_output=%s). "
        "Sharpening waits for the model, so slower models slow the run.",
        enhancer.backend, scale, every_n, max_roi_px, upscale_output,
    )
    return enhancer
