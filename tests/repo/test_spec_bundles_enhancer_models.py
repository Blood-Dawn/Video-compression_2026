"""svcs.spec ships every weight file the shipped enhancer backends look for (audit A02-001, A02-006)."""

import re
from pathlib import Path

from surveillance.engine.enhancement import enhancer

SPEC = (Path(__file__).resolve().parents[2] / "installer" / "svcs.spec").read_text(encoding="utf-8")


def _spec_names() -> set:
    return set(re.findall(r'"([\w.\-]+\.(?:pb|onnx))"', SPEC))


def test_every_onnx_enhancer_model_is_bundled():
    for meta in enhancer._ONNX_SR_MODELS.values():
        assert meta["filename"] in _spec_names()


def test_every_dnn_superres_weight_is_bundled():
    for meta in enhancer._DNN_SR_MODELS.values():
        for scale in meta["scales"]:
            assert meta["filename"].format(s=scale) in _spec_names()
