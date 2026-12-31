"""
Where the search models live and how it gets there.

Nothing is downloaded unless the user asks (the Set up button, or
``python -m surveillance.engine.search.model_files``). Every file comes from
one pinned revision and is checked against its SHA-256 before it is kept.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import urllib.request
from pathlib import Path
from typing import Callable

from surveillance.storage import paths

MODEL_ID = "siglip2-base-patch16-224-q4"
_REPO = "https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/resolve"
REVISION = "dedd1e35000301332db9d8d769b3c0f9d5af72ad"
VISION_FILE = "siglip2_vision.onnx"
TEXT_FILE = "siglip2_text.onnx"
TOKENIZER_FILE = "siglip2_tokenizer.json"

# local name -> (path in the repository, size in bytes, SHA-256)
FILES: dict[str, tuple[str, int, str]] = {
    VISION_FILE: ("onnx/vision_model_q4.onnx", 63267466,
                  "03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa"),
    TEXT_FILE: ("onnx/text_model_int8.onnx", 283438275,
                "3a0603d3a00c05a80a6ded4743c16aaac7b1e62cdcc7e362e7ce418659b96400"),
    TOKENIZER_FILE: ("tokenizer.json", 34363039,
                     "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322"),
}
TOTAL_BYTES = sum(size for _, size, _ in FILES.values())

# Deep search also needs a stronger object detector: D-FINE-M, Apache 2.0.
DETECTOR_FILE = "dfine_m_obj2coco.onnx"
_DETECTOR_URL = ("https://huggingface.co/onnx-community/dfine_m_obj2coco-ONNX/resolve/"
                 "a2e1133c83887da7d5a000a025594b9d69fef5c2/onnx/model.onnx")
DETECTOR_BYTES = 78624257
_DETECTOR_SHA256 = "347f2faba93248c2e7500c9e604317fb391706c58a04802dd908573376dc1323"


def model_dir() -> Path:
    override = os.environ.get("SVCS_SEARCH_MODEL_DIR", "").strip()
    return Path(override) if override else paths.data_dir() / "models" / "siglip2-base-patch16-224"


def installed(folder: Path | None = None) -> bool:
    folder = folder or model_dir()
    return all((folder / name).is_file() for name in FILES)


def detector_path(folder: Path | None = None) -> Path:
    return (folder or model_dir()) / DETECTOR_FILE


# D-FINE-M fine-tuned by this project (scripts/train/, models/dfine_vehicles/NOTICE.md).
# Vehicles and bicycles come from it, people and animals from the stock detector.
VEHICLE_DETECTOR_FILE = "dfine_m_virat_vehicles.onnx"
_VEHICLE_URL = ("https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v5.0.0/"
                + VEHICLE_DETECTOR_FILE)
VEHICLE_BYTES = 79018788
_VEHICLE_SHA256 = "97de4f4fd0b8deda23ece8734663201ddc565f1645db79f8d3f6863cf0d50cd0"


def vehicle_detector_path(folder: Path | None = None) -> Path:
    return (folder or model_dir()) / VEHICLE_DETECTOR_FILE


def download_detector(folder: Path | None = None,
                      progress: Callable[[int], None] = lambda n: None) -> Path:
    """Fetch the Deep search detector if it is not there yet."""
    dest = detector_path(folder)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        progress(DETECTOR_BYTES)
    else:
        _fetch(_DETECTOR_URL, dest, _DETECTOR_SHA256, progress)
    return dest


def download_vehicle_detector(folder: Path | None = None,
                              progress: Callable[[int], None] = lambda n: None) -> Path:
    """Fetch the vehicle detector if it is not there yet."""
    dest = vehicle_detector_path(folder)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        progress(VEHICLE_BYTES)
    else:
        _fetch(_VEHICLE_URL, dest, _VEHICLE_SHA256, progress)
    return dest


def _fetch(url: str, dest: Path, sha256: str, progress: Callable[[int], None]) -> None:
    """Download to a temporary file and keep it only if the hash matches."""
    digest = hashlib.sha256()
    handle, temp = tempfile.mkstemp(dir=dest.parent, suffix=".part")
    try:
        with os.fdopen(handle, "wb") as out, urllib.request.urlopen(url, timeout=60) as response:
            while chunk := response.read(1 << 20):
                digest.update(chunk)
                out.write(chunk)
                progress(len(chunk))
        if digest.hexdigest() != sha256:
            raise ValueError(f"{dest.name}: the download does not match its pinned SHA-256")
        os.replace(temp, dest)
    finally:
        Path(temp).unlink(missing_ok=True)


def download(folder: Path | None = None, progress: Callable[[int], None] = lambda n: None) -> Path:
    """Fetch any missing model file into ``folder``."""
    folder = folder or model_dir()
    folder.mkdir(parents=True, exist_ok=True)
    for name, (remote, size, sha256) in FILES.items():
        if (folder / name).is_file():
            progress(size)
            continue
        _fetch(f"{_REPO}/{REVISION}/{remote}", folder / name, sha256, progress)
    return folder


if __name__ == "__main__":
    print(f"Downloading about {(TOTAL_BYTES + DETECTOR_BYTES + VEHICLE_BYTES) // 1_000_000} MB to {model_dir()}")
    download()
    download_detector()
    download_vehicle_detector()
    print("Done.")
