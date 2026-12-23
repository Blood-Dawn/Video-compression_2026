"""
D-FINE-M (Apache 2.0) on ONNX Runtime, the detector behind Deep search.

The pipeline's YOLOv8-nano is built to keep up with a live camera. A search
runs afterwards, so it can afford a model that finds small, distant and partly
hidden cars and people that the live one misses.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from surveillance.engine.search.tracks import VEHICLES, iou

_SIZE = 640
_SAME_BOX = 0.7     # overlap above which "car" and "truck" are one vehicle
_MIN_LONG, _MIN_SHORT = 24, 10   # smaller than this is an unrecognisable blob
# Index in the model's output -> the name Deep search stores.
CLASSES = {0: "person", 1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck",
           15: "cat", 16: "dog"}


@dataclass(frozen=True)
class Found:
    name: str
    score: float
    box: tuple[int, int, int, int]  # x1, y1, x2, y2 in frame pixels


class DFineDetector:
    def __init__(self, path: str | Path, confidence: float = 0.5):
        import onnxruntime as ort
        available = ort.get_available_providers()
        providers = [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider") if p in available]
        self._session = ort.InferenceSession(str(path), providers=providers)
        self.confidence = confidence

    def infer(self, frame: np.ndarray) -> list[Found]:
        height, width = frame.shape[:2]
        small = cv2.resize(frame, (_SIZE, _SIZE), interpolation=cv2.INTER_LINEAR)
        blob = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).transpose(2, 0, 1)[None].astype(np.float32)
        logits, boxes = self._session.run(["logits", "pred_boxes"], {"pixel_values": blob / 255.0})
        return decode(logits[0], boxes[0], width, height, self.confidence)


def decode(logits: np.ndarray, boxes: np.ndarray, width: int, height: int,
           confidence: float) -> list[Found]:
    """Turn the model's scores and centre boxes into frame pixel boxes."""
    scores = 1.0 / (1.0 + np.exp(-logits))
    best = scores.argmax(axis=1)
    out = []
    for i in np.flatnonzero(scores.max(axis=1) >= confidence):
        name = CLASSES.get(int(best[i]))
        if name is None:
            continue
        cx, cy, w, h = boxes[i]
        x1, x2 = (int(np.clip(v * width, 0, width)) for v in (cx - w / 2, cx + w / 2))
        y1, y2 = (int(np.clip(v * height, 0, height)) for v in (cy - h / 2, cy + h / 2))
        if max(x2 - x1, y2 - y1) >= _MIN_LONG and min(x2 - x1, y2 - y1) >= _MIN_SHORT:
            out.append(Found(name, float(scores[i][best[i]]), (x1, y1, x2, y2)))
    return _one_per_vehicle(out)


def _one_per_vehicle(found: list[Found]) -> list[Found]:
    """The model can report one vehicle as two kinds; keep the surer one."""
    kept: list[Found] = []
    for item in sorted(found, key=lambda f: f.score, reverse=True):
        if not any(item.name in VEHICLES and other.name in VEHICLES
                   and iou(item.box, other.box) > _SAME_BOX for other in kept):
            kept.append(item)
    return kept
