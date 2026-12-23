"""
CLIP ViT-B/32 (MIT, OpenAI) on ONNX Runtime: turns pictures and phrases into
vectors that can be compared. Runs on this machine; the only network use is
the one-time download the user asks for (see model_files.py).
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from surveillance.engine.search.clip_tokenizer import ClipTokenizer
from surveillance.engine.search.model_files import MODEL_ID, model_dir

_SIZE = 224
_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)


def preprocess(image_bgr: np.ndarray) -> np.ndarray:
    """Pad to a square (a wide frame keeps its edges), resize and normalize."""
    height, width = image_bgr.shape[:2]
    side = max(height, width)
    top, left = (side - height) // 2, (side - width) // 2
    square = cv2.copyMakeBorder(image_bgr, top, side - height - top, left, side - width - left,
                                cv2.BORDER_CONSTANT, value=(0, 0, 0))
    method = cv2.INTER_AREA if side > _SIZE else cv2.INTER_CUBIC
    small = cv2.resize(square, (_SIZE, _SIZE), interpolation=method)
    rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    return ((rgb - _MEAN) / _STD).transpose(2, 0, 1)


def _unit(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=-1, keepdims=True)
    return (vectors / np.maximum(norms, 1e-12)).astype(np.float32)


class ClipModel:
    """The two halves of CLIP. Each session is opened on first use."""

    model_id = MODEL_ID

    def __init__(self, folder: str | Path | None = None):
        self.folder = Path(folder) if folder else model_dir()
        self._vision = None
        self._text = None
        self._tokenizer: ClipTokenizer | None = None

    def _session(self, name: str):
        import onnxruntime as ort
        return ort.InferenceSession(str(self.folder / name), providers=["CPUExecutionProvider"])

    def embed_images(self, images: list[np.ndarray]) -> np.ndarray:
        """One unit vector per BGR image, shape (n, 512)."""
        if not images:
            return np.zeros((0, 512), dtype=np.float32)
        if self._vision is None:
            self._vision = self._session("vision_model.onnx")
        batch = np.stack([preprocess(image) for image in images])
        name = self._vision.get_inputs()[0].name
        return _unit(self._vision.run(["image_embeds"], {name: batch})[0])

    def embed_text(self, text: str) -> np.ndarray:
        """One unit vector for a phrase."""
        if self._text is None:
            self._text = self._session("text_model.onnx")
            self._tokenizer = ClipTokenizer(self.folder / "vocab.json", self.folder / "merges.txt")
        ids = np.array([self._tokenizer.encode(text)], dtype=np.int64)
        feed = {i.name: ids if i.name == "input_ids" else np.ones_like(ids)
                for i in self._text.get_inputs()}
        return _unit(self._text.run(["text_embeds"], feed)[0])[0]
