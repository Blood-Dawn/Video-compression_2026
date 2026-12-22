"""
src/surveillance/engine/detection/onnx_backend.py

ONNX Runtime backend for YOLOv8-nano object detection (M2 TASK 2.1).

This is the slim-install inference path: it runs the exact same YOLOv8n model
as the PyTorch/ultralytics backend, but through ONNX Runtime instead of torch,
which is what lets TASK 2.2 make torch optional and shrink the installer from
multi-GB to a few hundred MB (PLAN-V2 §6).

The backend is intentionally detector-agnostic in shape: it takes a BGR image
(OpenCV) and returns a list of Detection(class_id, class_name, score, xyxy) in
the ORIGINAL image's pixel coordinates - the same information ObjectFilter
extracts from ultralytics result objects. A future swap to RT-DETR/another
permissive detector only has to produce the same Detection list.

The .onnx weights are produced once with
    yolo export model=yolov8n.pt format=onnx imgsz=640
and ship as an optional component (not committed). When onnxruntime or the
.onnx file is missing, ``available`` is False and the caller falls back to the
torch backend (or pass-through).

Author: Bloodawn (KheivenD), 2026-06-02 (TASK 2.1 - ONNX detection backend).
"""

from __future__ import annotations

import functools
import logging
import sys
from pathlib import Path
from typing import NamedTuple, Sequence

import cv2
import numpy as np

log = logging.getLogger(__name__)

# Standard 80-class COCO label order that YOLOv8 is trained on. Index == class id.
COCO_NAMES: tuple[str, ...] = (
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train",
    "truck", "boat", "traffic light", "fire hydrant", "stop sign",
    "parking meter", "bench", "bird", "cat", "dog", "horse", "sheep", "cow",
    "elephant", "bear", "zebra", "giraffe", "backpack", "umbrella", "handbag",
    "tie", "suitcase", "frisbee", "skis", "snowboard", "sports ball", "kite",
    "baseball bat", "baseball glove", "skateboard", "surfboard",
    "tennis racket", "bottle", "wine glass", "cup", "fork", "knife", "spoon",
    "bowl", "banana", "apple", "sandwich", "orange", "broccoli", "carrot",
    "hot dog", "pizza", "donut", "cake", "chair", "couch", "potted plant",
    "bed", "dining table", "toilet", "tv", "laptop", "mouse", "remote",
    "keyboard", "cell phone", "microwave", "oven", "toaster", "sink",
    "refrigerator", "book", "clock", "vase", "scissors", "teddy bear",
    "hair drier", "toothbrush",
)


_IMGSZ_NOTED: set = set()

# Detector sizes the user can pick. Smaller is faster, larger sees small or
# distant objects better. The 320 model is the one that ships as yolov8n.onnx;
# the others live beside it as yolov8n_<size>.onnx once exported.
DETECTOR_SIZES = (320, 416, 512, 640, 960, 1280)
_selected_size = None


def set_detector_size(size) -> None:
    """Choose the detector size for runs started after this call (None = default)."""
    global _selected_size
    try:
        size = int(size)
    except (TypeError, ValueError):
        _selected_size = None
        return
    _selected_size = size if size in DETECTOR_SIZES else None


def get_detector_size():
    return _selected_size


@functools.lru_cache(maxsize=4)
def _model_input_size(path: Path) -> int | None:
    """The square input size baked into an .onnx file, or None when unreadable."""
    try:
        import onnxruntime as ort
        dims = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"]).get_inputs()[0].shape
        h, w = dims[2], dims[3]
        return int(h) if isinstance(h, int) and h == w and h > 0 else None
    except Exception:  # noqa: BLE001 - only used to word a warning
        return None


def model_path_for_size(size) -> Path:
    """The model file for a size, or the default file when that size is not installed."""
    default = _default_model_path()
    if size in DETECTOR_SIZES:
        sized = default.with_name(f"{default.stem}_{size}{default.suffix}")
        if sized.is_file():
            return sized
        if size != (_model_input_size(default) or 320):
            log.warning("Detector size %d is not installed (%s); using %s instead.",
                        size, sized.name, default.name)
    return default

class Detection(NamedTuple):
    class_id: int
    class_name: str
    score: float
    xyxy: tuple[int, int, int, int]   # (x1, y1, x2, y2) in original image coords


class InferenceFailed(RuntimeError):
    """The ONNX session raised, so "no detections" would be a guess."""


def _default_model_path() -> Path:
    """Where to look for yolov8n.onnx (repo root by default).

    src/surveillance/engine/detection/onnx_backend.py -> parents[4] == repo root.
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and meipass:
        # PyInstaller puts the model at the bundle root (svcs.spec datas
        # dest "."), which is not parents[4] of this module when frozen.
        return Path(meipass) / "yolov8n.onnx"
    return Path(__file__).resolve().parents[4] / "yolov8n.onnx"


class YoloOnnxDetector:
    """YOLOv8-nano detector on ONNX Runtime.

    Args:
        model_path: path to the exported .onnx (default: <repo>/yolov8n.onnx).
        confidence: minimum class score to keep a detection (0-1).
        iou:        IoU threshold for non-max suppression.
        imgsz:      square input size the model was exported at (default 640).
        device:     "auto" / "cuda" / "cpu" - selects the ORT provider.
    """

    def __init__(
        self,
        model_path: str | None = None,
        confidence: float = 0.25,
        iou: float = 0.45,
        imgsz: int = 640,
        device: str = "auto",
    ) -> None:
        self.confidence = float(confidence)
        self.iou = float(iou)
        self.imgsz = int(imgsz)
        self.model_path = (Path(model_path) if model_path
                           else model_path_for_size(_selected_size))
        self._session = None
        self._input_name: str | None = None
        self._available = False
        self._inference_error_logged = False
        self.last_infer_failed = False
        self._load(device)

    # ------------------------------------------------------------------ load
    def _load(self, device: str) -> None:
        try:
            import onnxruntime as ort  # type: ignore
        except ImportError:
            log.info("onnxruntime not installed; ONNX detector unavailable.")
            return
        if not self.model_path.exists():
            log.info("ONNX model not found at %s; ONNX detector unavailable. "
                     "Export it with: yolo export model=yolov8n.pt format=onnx",
                     self.model_path)
            return
        try:
            providers = self._providers_for(ort, device)
            self._session = ort.InferenceSession(str(self.model_path), providers=providers)
            self._input_name = self._session.get_inputs()[0].name
            self._align_imgsz_to_model()
            self._available = True
            log.info("ONNX detector loaded: %s (providers=%s, imgsz=%s)",
                     self.model_path.name, self._session.get_providers(), self.imgsz)
        except Exception as exc:  # noqa: BLE001
            log.warning("Failed to load ONNX detector (%s); falling back.", exc)

    def _align_imgsz_to_model(self) -> None:
        """Read the model's own fixed input dims and use them for letterboxing.

        A .onnx export bakes in a fixed square size (``yolo export imgsz=N``).
        If that size does not match ``self.imgsz`` (e.g. the file on disk was
        exported at 320 while this class still defaults to 640), every
        inference call fails with an ONNX Runtime shape-mismatch error, which
        ``infer()`` swallows and turns into a silent empty detection list -
        object_type/vehicle_count/person_count then look "fine" (no crash)
        but are always empty/unknown. Trust the model over the constructor
        default so a differently-sized export just works.
        """
        try:
            dims = list(self._session.get_inputs()[0].shape)
        except Exception:  # noqa: BLE001
            return
        if len(dims) != 4:
            return
        h, w = dims[2], dims[3]
        if not (isinstance(h, int) and isinstance(w, int) and h > 0 and w > 0):
            return  # dynamic axes (e.g. "height"/"width" or None) - keep the default
        if h != w:
            log.warning("ONNX model has a non-square input (%sx%s); letterboxing "
                        "assumes square and may misbehave.", w, h)
            return
        if h != self.imgsz:
            key = (str(self.model_path), h)
            if key not in _IMGSZ_NOTED:  # once per process, not once per job
                _IMGSZ_NOTED.add(key)
                log.warning("ONNX model %s expects %dx%d input, not the configured "
                            "imgsz=%d; using %d to match the model.",
                            self.model_path.name, w, h, self.imgsz, h)
            self.imgsz = h

    @staticmethod
    def _providers_for(ort, device: str) -> Sequence[str]:
        avail = set(ort.get_available_providers())
        if device in ("auto", "cuda") and "CUDAExecutionProvider" in avail:
            return ["CUDAExecutionProvider", "CPUExecutionProvider"]
        return ["CPUExecutionProvider"]

    @property
    def available(self) -> bool:
        return self._available

    # ------------------------------------------------------- pre/post-process
    def _letterbox(self, img: np.ndarray) -> tuple[np.ndarray, float, tuple[int, int]]:
        """Resize keeping aspect ratio, pad to a square self.imgsz.

        Returns the padded image, the resize ratio, and the (pad_x, pad_y)
        offsets so detections can be mapped back to the original frame.
        """
        h, w = img.shape[:2]
        r = min(self.imgsz / h, self.imgsz / w)
        nh, nw = int(round(h * r)), int(round(w * r))
        resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
        pad_x = (self.imgsz - nw) // 2
        pad_y = (self.imgsz - nh) // 2
        canvas = np.full((self.imgsz, self.imgsz, 3), 114, dtype=np.uint8)
        canvas[pad_y:pad_y + nh, pad_x:pad_x + nw] = resized
        return canvas, r, (pad_x, pad_y)

    def infer(self, image_bgr: np.ndarray) -> list[Detection]:
        """Run detection on a BGR image; return detections in original coords."""
        if not self._available or image_bgr is None or image_bgr.size == 0:
            return []
        h0, w0 = image_bgr.shape[:2]
        canvas, ratio, (pad_x, pad_y) = self._letterbox(image_bgr)

        # BGR->RGB, HWC->CHW and /255 into one preallocated NCHW float32 blob
        # (float32 math, same values as astype-then-divide, one pass not three).
        blob = np.empty((1, 3, self.imgsz, self.imgsz), dtype=np.float32)
        np.divide(canvas[:, :, ::-1].transpose(2, 0, 1), 255.0, out=blob[0],
                  dtype=np.float32)

        self.last_infer_failed = False
        try:
            out = self._session.run(None, {self._input_name: blob})[0]
        except Exception as exc:  # noqa: BLE001
            self.last_infer_failed = True
            # A systemic failure (e.g. an input-shape mismatch) makes every
            # call return [] and leaves object_type/person_count unknown for
            # the whole video. Warn once per instance so it is visible, then
            # drop to debug so the log is not flooded once per frame.
            if not self._inference_error_logged:
                log.warning("ONNX inference failed (%s); object detection will "
                            "return no results until this is fixed. Further "
                            "occurrences are logged at debug level.", exc)
                self._inference_error_logged = True
            else:
                log.debug("ONNX inference error: %s", exc)
            return []

        # YOLOv8 output: (1, 84, N) -> (N, 84): 4 box (cx,cy,w,h) + 80 scores.
        pred = np.squeeze(out, axis=0)
        if pred.shape[0] in (84, len(COCO_NAMES) + 4):
            pred = pred.transpose(1, 0)
        if pred.shape[1] < 4 + len(COCO_NAMES):
            return []

        boxes_cxcywh = pred[:, :4]
        cls_scores = pred[:, 4:4 + len(COCO_NAMES)]
        class_ids = np.argmax(cls_scores, axis=1)
        scores = cls_scores[np.arange(cls_scores.shape[0]), class_ids]

        keep = scores >= self.confidence
        if not np.any(keep):
            return []
        boxes_cxcywh = boxes_cxcywh[keep]
        class_ids = class_ids[keep]
        scores = scores[keep]

        # Most YOLOv8 ONNX exports emit box coordinates as absolute pixels in
        # the letterboxed (self.imgsz x self.imgsz) canvas, which is what the
        # unletterbox math below assumes. Some export toolchains/opsets
        # instead emit coordinates normalized to [0, 1] of that canvas. A
        # real box in a self.imgsz-sized (e.g. 320 or 640) canvas will have
        # pixel-space coordinates well above 1.0, so if every surviving box's
        # coordinates are all <= ~1.5 they are essentially certainly
        # normalized, not pixels - scale them up before undoing the
        # letterbox, otherwise every box collapses to ~(0,0,0,0).
        if boxes_cxcywh.size and np.all(boxes_cxcywh <= 1.5):
            boxes_cxcywh = boxes_cxcywh * self.imgsz

        # cx,cy,w,h (letterbox space) -> x1,y1,x2,y2 (original image space).
        cx, cy, bw, bh = boxes_cxcywh.T
        x1 = (cx - bw / 2 - pad_x) / ratio
        y1 = (cy - bh / 2 - pad_y) / ratio
        x2 = (cx + bw / 2 - pad_x) / ratio
        y2 = (cy + bh / 2 - pad_y) / ratio
        x1 = np.clip(x1, 0, w0); y1 = np.clip(y1, 0, h0)
        x2 = np.clip(x2, 0, w0); y2 = np.clip(y2, 0, h0)

        # Class-aware NMS: shifting each class into its own band keeps a box of
        # one class from suppressing an overlapping box of another.
        boxes_xywh = np.stack([x1 + class_ids * (max(w0, h0) + 1), y1, x2 - x1, y2 - y1], axis=1)
        idxs = cv2.dnn.NMSBoxes(
            boxes_xywh.tolist(), scores.tolist(),
            score_threshold=self.confidence, nms_threshold=self.iou,
        )
        if idxs is None or len(idxs) == 0:
            return []
        idxs = np.array(idxs).flatten()

        dets: list[Detection] = []
        for i in idxs:
            cid = int(class_ids[i])
            name = COCO_NAMES[cid] if 0 <= cid < len(COCO_NAMES) else str(cid)
            dets.append(Detection(
                class_id=cid, class_name=name, score=float(scores[i]),
                xyxy=(int(x1[i]), int(y1[i]), int(x2[i]), int(y2[i])),
            ))
        return dets

    def class_names_in(self, image_bgr: np.ndarray, conf: float | None = None) -> set:
        """Convenience: the set of class names detected in an image (>= conf).

        Mirrors what ObjectFilter._classify_box_labels collects from a crop.
        Raises InferenceFailed when the session itself errored, so callers
        can tell a failure apart from an empty crop.
        """
        prev = self.confidence
        if conf is not None:
            self.confidence = float(conf)
        try:
            names = {d.class_name for d in self.infer(image_bgr)}
            if getattr(self, "last_infer_failed", False):
                raise InferenceFailed("ONNX inference failed")
            return names
        finally:
            self.confidence = prev
