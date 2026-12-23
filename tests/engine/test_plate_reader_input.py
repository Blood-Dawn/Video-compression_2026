"""The plate reader must open the clips SVCS itself writes, and pick an
upscaler that does not hurt the reading."""
import shutil
import subprocess

import pytest

from surveillance.engine.enhancement import enhancer as enh
from surveillance.engine.enhancement.plate_reader import PlateReader


class _NoText:
    name = "fake"
    available = True

    def ocr(self, image):
        return []


@pytest.mark.integration
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_reads_frames_from_an_av1_clip(tmp_path, monkeypatch):
    """Mode 2 and mode 3 clips are AV1, which OpenCV often cannot decode."""
    clip = tmp_path / "mode2.mp4"
    made = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=128x96:rate=10",
         "-t", "1", "-c:v", "libsvtav1", "-pix_fmt", "yuv420p", str(clip)],
        capture_output=True)
    if made.returncode:
        pytest.skip("this ffmpeg has no AV1 encoder")
    reader = PlateReader(enhancer=enh.Enhancer(use_nn=False, model="bicubic"))
    reader._ocr = _NoText()
    result = reader.read_plates_from_video(clip, sample_every_n_frames=2)
    assert result.frames_examined == 5


def test_default_upscaler_is_never_real_esrgan(tmp_path, monkeypatch):
    """Real-ESRGAN read fewer plates than plain bicubic and took far longer."""
    for name in ("RealESRGAN_x4plus.pth", "realesr-general-x4v3.onnx"):
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setattr(enh, "_DEFAULT_MODELS_DIR", tmp_path)
    asked = []
    real = enh.Enhancer

    def spy(*args, **kwargs):
        asked.append(kwargs.get("model"))
        return real(*args, **kwargs)

    monkeypatch.setattr(enh, "Enhancer", spy)
    assert PlateReader()._make_enhancer().backend == "bicubic"
    assert not {"realesrgan", "realesrgan_onnx"} & set(asked)
