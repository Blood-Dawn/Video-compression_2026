"""
Where the CLIP model lives and how it gets there.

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

MODEL_ID = "clip-vit-base-patch32-int8"
_REPO = "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve"
REVISION = "6b7c523703ae26e39be4b03774966f8571c7f523"

# local name -> (path in the repository, size in bytes, SHA-256)
FILES: dict[str, tuple[str, int, str]] = {
    "vision_model.onnx": ("onnx/vision_model_quantized.onnx", 89117001,
                          "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299"),
    "text_model.onnx": ("onnx/text_model_quantized.onnx", 64504507,
                        "73baab855d406190da9faa498cfedf65f15cf309f4cc7385b7b032e6d08e5c3a"),
    "vocab.json": ("vocab.json", 862328,
                   "5047b556ce86ccaf6aa22b3ffccfc52d391ea4accdab9c2f2407da5b742d4363"),
    "merges.txt": ("merges.txt", 524619,
                   "9fd691f7c8039210e0fced15865466c65820d09b63988b0174bfe25de299051a"),
}
TOTAL_BYTES = sum(size for _, size, _ in FILES.values())


def model_dir() -> Path:
    override = os.environ.get("SVCS_CLIP_DIR", "").strip()
    return Path(override) if override else paths.data_dir() / "models" / "clip-vit-base-patch32"


def installed(folder: Path | None = None) -> bool:
    folder = folder or model_dir()
    return all((folder / name).is_file() for name in FILES)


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
    print(f"Downloading about {TOTAL_BYTES // 1_000_000} MB to {model_dir()}")
    download()
    print("Done.")
