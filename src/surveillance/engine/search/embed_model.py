"""
SigLIP 2 base (Apache 2.0, Google) on ONNX Runtime: turns pictures and phrases
into vectors that can be compared. Runs on this machine; the only network use
is the one-time download the user asks for (see model_files.py).
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from surveillance.engine.search.model_files import (
    MODEL_ID, TEXT_FILE, TOKENIZER_FILE, VISION_FILE, model_dir)
from surveillance.engine.search.tokenizer import Tokenizer

_SIZE = 224


def preprocess(image_bgr: np.ndarray) -> np.ndarray:
    """Resize to the model's square and scale to -1..1.

    The whole picture is squeezed into the square, as the model was trained,
    so a wide frame keeps its edges.
    """
    method = cv2.INTER_AREA if max(image_bgr.shape[:2]) > _SIZE else cv2.INTER_CUBIC
    small = cv2.resize(image_bgr, (_SIZE, _SIZE), interpolation=method)
    rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    return ((rgb - 0.5) / 0.5).transpose(2, 0, 1)


def _unit(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=-1, keepdims=True)
    return (vectors / np.maximum(norms, 1e-12)).astype(np.float32)


class EmbeddingModel:
    """The two halves of the model. Each session is opened on first use."""

    model_id = MODEL_ID

    def __init__(self, folder: str | Path | None = None):
        self.folder = Path(folder) if folder else model_dir()
        self._vision = None
        self._text = None
        self._tokenizer: Tokenizer | None = None

    def _session(self, name: str):
        import onnxruntime as ort
        return ort.InferenceSession(str(self.folder / name), providers=["CPUExecutionProvider"])

    def embed_images(self, images: list[np.ndarray]) -> np.ndarray:
        """One unit vector per BGR image, shape (n, 768).

        One picture per run: the quantized weights can make a vector depend on
        what else is in its batch.
        """
        if not images:
            return np.zeros((0, 768), dtype=np.float32)
        if self._vision is None:
            self._vision = self._session(VISION_FILE)
        name = self._vision.get_inputs()[0].name
        vectors = [self._vision.run(["pooler_output"], {name: preprocess(image)[None]})[0]
                   for image in images]
        return _unit(np.concatenate(vectors))

    def embed_text(self, text: str) -> np.ndarray:
        """One unit vector for a phrase."""
        if self._text is None:
            self._text = self._session(TEXT_FILE)
            self._tokenizer = Tokenizer(self.folder / TOKENIZER_FILE)
        ids = np.array([self._tokenizer.encode(text)], dtype=np.int64)
        name = self._text.get_inputs()[0].name
        return _unit(self._text.run(["pooler_output"], {name: ids})[0])[0]
