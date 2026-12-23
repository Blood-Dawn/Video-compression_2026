"""The two models that have no ready-made ONNX file can be built from pinned sources."""

import importlib.util
import sys
from pathlib import Path

import pytest

from surveillance.engine.detection.pose_onnx_backend import _default_model_path as pose_path
from surveillance.engine.enhancement import enhancer

ROOT = Path(__file__).resolve().parents[2]


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "export_onnx_models", ROOT / "scripts" / "release" / "export_onnx_models.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


exp = _load_script()


def test_outputs_are_where_the_app_looks():
    assert exp.OUTPUTS["realesr-general"] == (
        ROOT / "models" / enhancer._ONNX_SR_MODELS["realesrgan_onnx"]["filename"])
    assert exp.OUTPUTS["pose"] == pose_path()


def test_sources_are_pinned_and_hashed():
    for _name, url, sha, _size in exp.SOURCES.values():
        assert url.startswith("https://github.com/")
        assert "/releases/download/v" in url and len(sha) == 64


def test_missing_export_tools_fail_with_the_install_command(monkeypatch, tmp_path, capsys):
    monkeypatch.setitem(sys.modules, "torch", None)
    monkeypatch.setitem(exp.OUTPUTS, "realesr-general", tmp_path / "x.onnx")
    monkeypatch.setattr(sys, "argv", ["export_onnx_models.py", "realesr-general"])
    assert exp.main() == 1
    assert "--extra torch --extra onnx-export" in capsys.readouterr().out
    assert not (tmp_path / "x.onnx").exists()


def test_the_network_matches_the_published_shape():
    torch = pytest.importorskip("torch")
    net = exp._srvgg(torch)
    with torch.no_grad():
        assert tuple(net(torch.zeros(1, 3, 8, 6)).shape) == (1, 3, 32, 24)
    assert "body.0.weight" in net.state_dict() and "body.66.weight" in net.state_dict()


def test_the_installer_bundles_the_pose_model():
    spec = (ROOT / "installer" / "svcs.spec").read_text(encoding="utf-8")
    assert '"yolov8n-pose.onnx"' in spec
