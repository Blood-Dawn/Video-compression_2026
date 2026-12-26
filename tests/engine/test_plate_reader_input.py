"""The plate reader must open the clips SVCS itself writes, and pick an
upscaler that does not hurt the reading."""
import shutil
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from surveillance.engine.enhancement import enhancer as enh
from surveillance.engine.enhancement import plate_reader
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


@pytest.mark.parametrize("mode, expected", [("rgb", [30, 20, 10]), ("grayscale", 22)])
def test_crops_reach_the_model_in_its_colour_order(mode, expected):
    """OpenCV pictures are BGR, and fast-plate-ocr takes arrays as they are."""
    seen = []

    class _Recorder:
        config = SimpleNamespace(image_color_mode=mode)

        def run(self, crop, return_confidence=False):
            seen.append(crop)
            return []

    backend = object.__new__(plate_reader._FastPlateOcrBackend)
    backend._recognizer, backend._detector = _Recorder(), None
    backend.ocr(np.full((4, 4, 3), (10, 20, 30), dtype=np.uint8))
    assert seen[0][0, 0].tolist() == expected


def test_a_locally_trained_model_can_be_named(monkeypatch, tmp_path):
    model, config = tmp_path / "mine.onnx", tmp_path / "mine.yaml"
    model.write_bytes(b"x")
    config.write_bytes(b"x")
    calls = []
    monkeypatch.setenv("SVCS_PLATE_OCR_MODEL", str(model))
    monkeypatch.setenv("SVCS_PLATE_OCR_CONFIG", str(config))
    monkeypatch.setitem(sys.modules, "fast_plate_ocr", SimpleNamespace(
        LicensePlateRecognizer=lambda *a, **kw: calls.append(kw) or object()))
    monkeypatch.setitem(sys.modules, "open_image_models", SimpleNamespace(
        LicensePlateDetector=lambda *a, **kw: None, create_detector=lambda *a, **kw: None))

    plate_reader._FastPlateOcrBackend()

    assert calls == [{"onnx_model_path": model, "plate_config_path": config,
                      "providers": ["CPUExecutionProvider"]}]
