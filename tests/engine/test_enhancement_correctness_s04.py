"""Correctness fixes from the S04 review of the enhancement package.

S04-002 / S04-022: upscale_frame returns the requested scale even when the
                   loaded model runs at another one.
S04-012: plate SR failures are counted, warned about, and the backend name
         drops to bicubic when SR never ran.
S04-023: a benchmark variant whose SR raised leaves those frames out and warns.
S04-010 / S04-024: the missing OCR hints name the supported install path.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from surveillance.engine.enhancement import enhancement_benchmark as eb
from surveillance.engine.enhancement.enhancer import Enhancer
from surveillance.engine.enhancement.plate_reader import PlateReader


class _FixedX4Model:
    """A dnn_superres-like upsampler that always returns x4."""

    def upsample(self, frame):
        return cv2.resize(frame, None, fx=4, fy=4, interpolation=cv2.INTER_NEAREST)


def _enhancer_with_x4_model(requested_scale):
    enh = Enhancer(scale=requested_scale, use_nn=False)
    enh._using_nn = True
    enh._upsampler = _FixedX4Model()
    enh._active_scale = 4
    return enh


# S04-002 / S04-022 -----------------------------------------------------------

def test_model_output_is_resized_to_the_requested_scale():
    enh = _enhancer_with_x4_model(2)
    out = enh.upscale_frame(np.zeros((30, 40, 3), dtype=np.uint8))
    assert out.shape == (60, 80, 3)


def test_explicit_scale_argument_wins_over_the_model_scale():
    enh = _enhancer_with_x4_model(4)
    out = enh.upscale_frame(np.zeros((30, 40, 3), dtype=np.uint8), scale=2)
    assert out.shape == (60, 80, 3)


def test_matching_scale_keeps_model_output_untouched():
    enh = _enhancer_with_x4_model(4)
    frame = np.random.default_rng(0).integers(0, 255, (10, 12, 3), dtype=np.uint8)
    out = enh.upscale_frame(frame)
    assert np.array_equal(out, _FixedX4Model().upsample(frame))


def test_benchmark_crop_matches_baseline_when_model_scale_differs():
    enh = _enhancer_with_x4_model(2)
    frame = np.random.default_rng(1).integers(0, 255, (120, 160, 3), dtype=np.uint8)
    variants, sums = eb._new_accumulators()
    eb._accumulate_frame(frame, (20, 30, 50, 50), enh, 2, None, variants, sums)
    # Same-shaped crops give PSNR and SSIM; mismatched ones gave None before.
    assert sums["full_frame_sr"]["psnr_n"] == 1
    assert sums["roi_only_sr"]["ssim_n"] == 1


# S04-023 -------------------------------------------------------------------

class _BrokenEnhancer:
    backend = "realesrgan-cuda"

    def upscale_frame(self, frame, scale=4):
        raise RuntimeError("CUDA out of memory")


def test_failed_sr_frames_are_left_out_not_scored_as_baseline():
    frame = np.random.default_rng(2).integers(0, 255, (120, 160, 3), dtype=np.uint8)
    variants, sums = eb._new_accumulators()
    for _ in range(3):
        eb._accumulate_frame(frame, (20, 30, 50, 50), _BrokenEnhancer(), 2, None, variants, sums)
    assert sums["full_frame_sr"]["failed"] == 3
    assert sums["roi_only_sr"]["failed"] == 3
    assert sums["full_frame_sr"]["sharp_roi"] == 0.0
    assert sums["full_frame_sr"]["psnr_n"] == 0
    eb._summarize_variants(variants, sums, 3)
    assert variants["no_enhancement"].avg_sharpness_roi > 0
    assert variants["full_frame_sr"].avg_sharpness_roi in (0, 0.0, None)


def _write_video(path: Path, n_frames=20, w=320, h=180):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 15.0, (w, h))
    try:
        for i in range(n_frames):
            writer.write(np.full((h, w, 3), (i * 9) % 256, dtype=np.uint8))
    finally:
        writer.release()


def test_benchmark_warns_when_sr_failed(tmp_path):
    video = tmp_path / "clip.mp4"
    _write_video(video)
    res = eb.benchmark_enhancement(video, (20, 30, 50, 50), enhancer=_BrokenEnhancer(),
                                   sample_every_n_frames=5, max_frames=3, sr_scale=2)
    assert res.frames_examined == 3
    assert any("Full-frame SR failed on 3 of 3" in w for w in res.warnings)
    assert any("ROI-only SR failed on 3 of 3" in w for w in res.warnings)


# S04-012 -------------------------------------------------------------------

class _FakeOcr:
    name = "fake-ocr"
    available = True

    def ocr(self, frame):
        return [("ABC1234", 0.9, (0, 0, 10, 10))]


def test_plate_sr_failures_are_reported(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    _write_video(video)
    reader = PlateReader(enhancer=_BrokenEnhancer())
    monkeypatch.setattr(reader, "_ocr", _FakeOcr())
    res = reader.read_plates_from_video(video, sample_every_n_frames=5, max_frames=3)
    assert any("Super-resolution failed on 3 of 3" in w for w in res.warnings)
    assert res.sr_backend == "bicubic"


# S04-010 / S04-024 -----------------------------------------------------------

class _NoOcr:
    name = "none"
    available = False

    def ocr(self, frame):
        return []


def test_missing_ocr_hint_names_the_onnx_recipe(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    _write_video(video, n_frames=2)
    reader = PlateReader(enhancer=_BrokenEnhancer())
    monkeypatch.setattr(reader, "_ocr", _NoOcr())
    res = reader.read_plates_from_video(video, max_frames=1)
    hint = next(w for w in res.warnings if "No OCR backend" in w)
    assert "--no-deps" in hint and "install_plates.ps1" in hint
    assert "pip install easyocr" not in hint


def test_benchmark_ocr_hint_has_no_missing_extra(monkeypatch):
    from surveillance.engine.enhancement import plate_reader

    monkeypatch.setattr(plate_reader, "_select_backend", lambda *a, **k: _NoOcr())
    warnings = []
    eb._setup_ocr(True, "auto", None, warnings)
    assert warnings and "plates-fallback" not in warnings[0]
    assert "--no-deps" in warnings[0]
