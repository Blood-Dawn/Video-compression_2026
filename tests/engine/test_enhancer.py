"""
test_enhancer.py

Unit tests for src/surveillance/engine/enhancement/enhancer.py.

These tests are designed to pass even without Real-ESRGAN installed or
model weights downloaded. The bicubic fallback is exercised in all cases
so CI can run the full test suite without extra setup.

Author: Victor Teixeira
"""

import numpy as np
import pytest
from surveillance.engine.enhancement.enhancer import Enhancer


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def enhancer():
    """Enhancer with no model path - always uses bicubic fallback."""
    return Enhancer(model_path="nonexistent_model.pth", scale=4)


@pytest.fixture
def small_frame():
    """32 × 32 BGR frame filled with a gradient."""
    frame = np.zeros((32, 32, 3), dtype=np.uint8)
    for i in range(32):
        frame[i, :, :] = i * 8   # horizontal gradient
    return frame


# ---------------------------------------------------------------------------
# Backend detection
# ---------------------------------------------------------------------------

def test_backend_is_bicubic_without_weights(enhancer):
    assert enhancer.backend == "bicubic"


def test_backend_is_realesrgan_or_bicubic_with_default_path():
    """
    Instantiating with the default path should never raise - it should
    either load the model (if weights exist) or fall back gracefully.

    backend is "realesrgan-<device>" (e.g. "realesrgan-cuda", "realesrgan-cpu")
    when the model actually loaded, never bare "realesrgan" - that bare form
    would mean the honesty check in pipeline.py silently regressed to
    ignoring the device suffix. On a machine with weights present and a
    working basicsr/torchvision install (see
    enhancer._ensure_torchvision_functional_tensor_shim) this really does
    load, so "always falls back to bicubic in tests" is not a safe
    assumption to bake in here.
    """
    e = Enhancer()
    assert e.backend == "bicubic" or e.backend.startswith("realesrgan-")


# ---------------------------------------------------------------------------
# upscale_frame - output shape
# ---------------------------------------------------------------------------

def test_upscale_frame_output_shape_x4(enhancer, small_frame):
    out = enhancer.upscale_frame(small_frame, scale=4)
    expected_h = small_frame.shape[0] * 4
    expected_w = small_frame.shape[1] * 4
    assert out.shape == (expected_h, expected_w, 3)


def test_upscale_frame_output_shape_x2(enhancer, small_frame):
    out = enhancer.upscale_frame(small_frame, scale=2)
    assert out.shape == (small_frame.shape[0] * 2, small_frame.shape[1] * 2, 3)


def test_upscale_frame_uses_instance_scale_when_no_override(small_frame):
    e = Enhancer(model_path="nonexistent.pth", scale=2)
    out = e.upscale_frame(small_frame)   # no scale arg
    assert out.shape == (small_frame.shape[0] * 2, small_frame.shape[1] * 2, 3)


def test_upscale_frame_output_dtype(enhancer, small_frame):
    out = enhancer.upscale_frame(small_frame)
    assert out.dtype == np.uint8


def test_upscale_frame_is_not_all_zeros(enhancer, small_frame):
    out = enhancer.upscale_frame(small_frame)
    assert out.sum() > 0


# ---------------------------------------------------------------------------
# upscale_frame - error handling
# ---------------------------------------------------------------------------

def test_upscale_frame_raises_on_empty_array(enhancer):
    with pytest.raises(ValueError, match="empty frame"):
        enhancer.upscale_frame(np.array([]))


# ---------------------------------------------------------------------------
# upscale_roi - output shape equals input shape
# ---------------------------------------------------------------------------

def test_upscale_roi_output_shape_matches_input(enhancer, small_frame):
    bbox = (4, 4, 16, 16)
    out = enhancer.upscale_roi(small_frame, bbox)
    assert out.shape == small_frame.shape


def test_upscale_roi_does_not_mutate_original(enhancer, small_frame):
    original = small_frame.copy()
    bbox = (0, 0, 16, 16)
    enhancer.upscale_roi(small_frame, bbox)
    np.testing.assert_array_equal(small_frame, original)


def test_upscale_roi_outside_frame_returns_copy(enhancer, small_frame):
    """A bbox entirely outside the frame should return a clean copy."""
    bbox = (100, 100, 10, 10)   # beyond 32 × 32 frame
    out = enhancer.upscale_roi(small_frame, bbox)
    assert out.shape == small_frame.shape


def test_upscale_roi_full_frame_bbox(enhancer, small_frame):
    h, w = small_frame.shape[:2]
    bbox = (0, 0, w, h)
    out = enhancer.upscale_roi(small_frame, bbox)
    assert out.shape == small_frame.shape


def test_upscale_roi_clamped_negative_coords(enhancer, small_frame):
    """Negative x/y should be clamped, not raise."""
    bbox = (-5, -5, 20, 20)
    out = enhancer.upscale_roi(small_frame, bbox)
    assert out.shape == small_frame.shape


# ---------------------------------------------------------------------------
# upscale_roi - error handling
# ---------------------------------------------------------------------------

def test_upscale_roi_raises_on_empty_frame(enhancer):
    with pytest.raises(ValueError, match="empty frame"):
        enhancer.upscale_roi(np.array([]), (0, 0, 10, 10))


# ---------------------------------------------------------------------------
# 6-model registry (ESPCN/FSRCNN/EDSR/LapSRN via cv2.dnn_superres,
# RealESRGAN/RealESRNet via basicsr RRDBNet) - added 2026-09-24 when these
# were given real code after being briefly offered with none at all.
# ---------------------------------------------------------------------------

from surveillance.engine.enhancement.enhancer import ALL_MODEL_IDS, _nearest_supported_scale  # noqa: E402


def test_all_model_ids_matches_gui_dropdown():
    """Keeps enhancer.py's registry and surveillance/server/state.py's _VALID_MODELS from
    silently drifting apart - a model missing from either side would make
    the GUI offer something the backend rejects, or accept something the
    GUI never lets you pick."""
    from surveillance.server.state import _VALID_MODELS
    assert ALL_MODEL_IDS == _VALID_MODELS


def test_nearest_supported_scale_exact_match():
    assert _nearest_supported_scale("espcn", 3) == 3
    assert _nearest_supported_scale("edsr", 2) == 2


def test_nearest_supported_scale_snaps_lapsrn_x3_to_something_it_ships():
    """LapSRN's real weights are only x2/x4/x8 - there is no x3 file, so a
    scale=3 request must snap to whichever of those is closest rather than
    trying (and failing) to read a LapSRN_x3.pb that doesn't exist."""
    snapped = _nearest_supported_scale("lapsrn", 3)
    assert snapped in (2, 4)


def test_unrecognised_model_falls_back_to_bicubic():
    e = Enhancer(model="not_a_real_model")
    assert e.backend == "bicubic"
    assert e.model_id == "bicubic"


def test_bicubic_explicit_never_loads_a_model_even_if_weights_exist():
    """The explicit 'bicubic' choice must skip model loading entirely, not
    just prefer bicubic - this is the exact bug class that made the old
    dropdown dishonest (a model silently running despite being told not to)."""
    e = Enhancer(model="realesrgan", use_nn=False)
    assert e.backend == "bicubic"


@pytest.mark.parametrize("model_id,algo", [
    ("espcn", "espcn"),
    ("fsrcnn", "fsrcnn"),
    ("edsr", "edsr"),
    ("lapsrn", "lapsrn"),
])
def test_dnn_superres_model_loads_and_upscales_when_weights_present(model_id, algo, small_frame):
    """Live-loads the real weights file when present on this machine (CI
    without the weights present still passes: absence is exactly the
    documented bicubic-fallback path, already covered above)."""
    e = Enhancer(model=model_id, scale=4)
    if e.backend == "bicubic":
        pytest.skip(f"{model_id} weights not present in models/ on this machine")
    assert e.backend.startswith(f"{model_id}-")
    out = e.upscale_frame(small_frame)
    assert out.shape[0] > small_frame.shape[0]
    assert out.shape[1] > small_frame.shape[1]
    assert out.dtype == np.uint8


def test_realesrnet_loads_and_upscales_when_weights_present(small_frame):
    e = Enhancer(model="realesrnet", scale=4)
    if e.backend == "bicubic":
        pytest.skip("RealESRNet_x4plus.pth not present in models/ on this machine")
    assert e.backend.startswith("realesrnet-")
    out = e.upscale_frame(small_frame)
    assert out.shape == (small_frame.shape[0] * 4, small_frame.shape[1] * 4, 3)


# ---------------------------------------------------------------------------
# scale attribute
# ---------------------------------------------------------------------------

def test_custom_scale_stored(small_frame):
    e = Enhancer(model_path="nonexistent.pth", scale=2)
    assert e.scale == 2

# ---------------------------------------------------------------------------
# Small-crop RRDBNet padding guard (regression: RuntimeError('Padding size
# should be less than the corresponding input dimension...') on a 10x19px
# tracked-object ROI, see src/surveillance/engine/enhancement/enhancer.py::_enhance_rrdbnet)
# ---------------------------------------------------------------------------

class _FakeRRDBUpsampler:
    """ Stands in for realesrgan.RealESRGANer without needing weights or
    torch installed. Mirrors the one behaviour these tests care about:
    it raises the exact RuntimeError PyTorch's reflect pad raises when a
    caller feeds it something smaller than MIN_OK on a side, so a test
    calling _enhance_rrdbnet with an unpadded tiny frame fails loudly if
    the padding guard ever regresses. """

    MIN_OK = 11  # anything at or below this must never reach .enhance() unpadded

    def enhance(self, img, outscale=4):
        h, w = img.shape[:2]
        if h <= self.MIN_OK or w <= self.MIN_OK:
            raise RuntimeError(
                "Argument #6: Padding size should be less than the corresponding "
                "input dimension, but got: padding (0, 0) at dimension 3 of input "
                f"[1, 3, {h}, {w}]"
            )
        out = np.repeat(np.repeat(img, outscale, axis=0), outscale, axis=1)
        return out, None


def _rrdb_enhancer():
    """ An Enhancer wired to the fake RRDBNet backend above, bypassing
    _load_rrdbnet entirely so this test needs neither torch nor real
    weights on disk. """
    e = Enhancer(model_path="nonexistent_model.pth", scale=4)
    e._using_nn = True
    e._active_scale = 4
    e._rrdb_upsampler = _FakeRRDBUpsampler()
    return e


@pytest.mark.parametrize("h,w", [(10, 19), (1, 1), (5, 40), (40, 5)])
def test_enhance_rrdbnet_pads_tiny_crops_instead_of_crashing(h, w):
    """ The exact failure mode reported in the field: a small tracked-"
    object ROI (10x19px) crashed with RealESRGANer's default pre_pad=10
    before this fix. Every one of these shapes has a side at or under the
    fake backend's MIN_OK, so an unguarded call would raise; reaching a
    correctly-scaled result at all proves _enhance_rrdbnet padded first. """
    e = _rrdb_enhancer()
    frame = np.zeros((h, w, 3), dtype=np.uint8)
    out = e.upscale_frame(frame)
    assert out.shape == (h * 4, w * 4, 3)


def test_enhance_rrdbnet_leaves_large_crops_unpadded():
    """ A crop already comfortably above the minimum should pass straight
    through with no padding artefact at the edges. """
    e = _rrdb_enhancer()
    frame = np.zeros((32, 48, 3), dtype=np.uint8)
    out = e.upscale_frame(frame)
    assert out.shape == (32 * 4, 48 * 4, 3)


@pytest.mark.parametrize("model_id", ["realesrgan", "realesrnet"])
def test_rrdbnet_upscales_a_realworld_tiny_roi_when_weights_present(model_id):
    """ End-to-end version of the regression above against the real
    realesrgan/basicsr stack, when it and the weights are actually
    installed on this machine - skipped otherwise, same convention as the
    other live-weights tests in this file. """
    e = Enhancer(model=model_id, scale=4)
    if e.backend == "bicubic":
        pytest.skip(f"{model_id} weights not present in models/ on this machine")
    tiny = np.random.randint(0, 255, (10, 19, 3), dtype=np.uint8)
    out = e.upscale_frame(tiny)
    assert out.shape == (40, 76, 3)
    assert out.dtype == np.uint8


def test_concurrent_upscales_never_overlap_in_the_backend():
    import threading
    import time

    active = []
    overlaps = []

    class _Backend:
        def upsample(self, frame):
            active.append(1)
            if len(active) > 1:
                overlaps.append(1)
            time.sleep(0.02)
            active.pop()
            return np.repeat(np.repeat(frame, 2, axis=0), 2, axis=1)

    enh = Enhancer(scale=2)
    enh._using_nn = True
    enh._upsampler = _Backend()
    frame = np.zeros((16, 16, 3), np.uint8)
    threads = [threading.Thread(target=lambda: enh.upscale_frame(frame)) for _ in range(2)]
    threads += [threading.Thread(target=lambda: enh.upscale_roi(frame, (0, 0, 8, 8)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert overlaps == []


def test_default_enhancer_takes_the_first_model_that_loads(monkeypatch):
    from surveillance.engine.enhancement import enhancer as em
    built = []

    class FakeEnhancer:
        def __init__(self, scale=4, device=None, model="bicubic"):
            built.append(model)
            self.backend = "bicubic" if model in ("realesrgan", "realesrgan_onnx") else f"{model}-cpu"

    monkeypatch.setattr(em, "Enhancer", FakeEnhancer)
    assert em.build_default_enhancer(4, None).backend == "fsrcnn-cpu"
    assert built == ["realesrgan", "realesrgan_onnx", "fsrcnn"]


def test_default_enhancer_falls_back_to_bicubic_when_nothing_loads(monkeypatch):
    from surveillance.engine.enhancement import enhancer as em

    class Bicubic:
        backend = "bicubic"

        def __init__(self, **k):
            pass

    monkeypatch.setattr(em, "Enhancer", Bicubic)
    assert em.build_default_enhancer().backend == "bicubic"
