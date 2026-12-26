"""
BlurHash encoder (https://blurha.sh) for Library thumbnail placeholders.

A BlurHash is a ~28 character string that decodes to a blurred version of a
picture. The server writes one next to each cached thumbnail and sends it with
the listing, so the grid can paint the clip's colours before the JPEG arrives.

Author: Bloodawn (KheivenD), 2026-12-26.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_ALPHABET = ("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
             "#$%*+,-.:;=?@[]^_{|}~")


def _b83(value: int, length: int) -> str:
    return "".join(_ALPHABET[(value // 83 ** (length - i)) % 83]
                   for i in range(1, length + 1))


def _to_linear(rgb: np.ndarray) -> np.ndarray:
    v = rgb.astype(np.float64) / 255.0
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def _to_srgb(v: float) -> int:
    v = max(0.0, min(1.0, v))
    s = v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055
    return int(s * 255 + 0.5)


def encode(rgb: np.ndarray, x_parts: int = 4, y_parts: int = 3) -> str:
    """Encode an H x W x 3 RGB uint8 array."""
    h, w = rgb.shape[:2]
    lin = _to_linear(rgb)
    xs = np.arange(w) / w
    ys = np.arange(h) / h
    factors = []
    for j in range(y_parts):
        for i in range(x_parts):
            basis = np.outer(np.cos(math.pi * j * ys), np.cos(math.pi * i * xs))
            norm = 1.0 if i == 0 and j == 0 else 2.0
            factors.append(norm * (lin * basis[:, :, None]).sum(axis=(0, 1)) / (w * h))
    dc, ac = factors[0], factors[1:]
    out = _b83((x_parts - 1) + (y_parts - 1) * 9, 1)
    peak = max((float(np.abs(f).max()) for f in ac), default=0.0)
    q_peak = max(0, min(82, int(peak * 166 - 0.5))) if ac else 0
    scale = (q_peak + 1) / 166.0
    out += _b83(q_peak, 1)
    out += _b83((_to_srgb(dc[0]) << 16) + (_to_srgb(dc[1]) << 8) + _to_srgb(dc[2]), 4)
    for f in ac:
        q = [max(0, min(18, int(math.floor(
            math.copysign(abs(c / scale) ** 0.5, c) * 9 + 9.5)))) for c in f]
        out += _b83(q[0] * 361 + q[1] * 19 + q[2], 2)
    return out


def sidecar(thumb: Path) -> Path:
    return thumb.with_suffix(".blurhash")


def write_for(thumb: Path) -> None:
    """Write the sidecar for a thumbnail. Best effort: a placeholder is optional."""
    try:
        import cv2
        img = cv2.imread(str(thumb))
        if img is None:
            return
        small = cv2.resize(img, (32, 18), interpolation=cv2.INTER_AREA)
        sidecar(thumb).write_text(encode(small[:, :, ::-1]), encoding="ascii")
    except (ImportError, OSError, ValueError):
        pass


def read_for(thumb: Path) -> str | None:
    try:
        return sidecar(thumb).read_text(encoding="ascii") or None
    except (OSError, UnicodeDecodeError):
        return None
