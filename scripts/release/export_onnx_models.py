"""
scripts/release/export_onnx_models.py

Builds the two ONNX models that upstream only publishes as PyTorch weights:

    realesr-general   models/realesr-general-x4v3.onnx  (Real-ESRGAN General sharpening)
    pose              yolov8n-pose.onnx                 (pose check)

Usage:
    uv sync --extra torch --extra onnx-export
    uv run python scripts/release/export_onnx_models.py          # both
    uv run python scripts/release/export_onnx_models.py pose     # one

The torch tools are only needed to build the files. The app runs them on
ONNX Runtime. Each download is checked against a pinned SHA-256 before it is
loaded, because a .pt or .pth file is a pickle.

Author: Bloodawn (KheivenD).
"""

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from download_enhance_models import REPO_ROOT, _download  # noqa: E402

# (filename, source URL, SHA-256, approx size for the progress message)
SOURCES = {
    "realesr-general": (
        "realesr-general-x4v3.pth",
        "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth",
        "8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292",
        "5 MB"),
    "pose": (
        "yolov8n-pose.pt",
        "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolov8n-pose.pt",
        "c6fa93dd1ee4a2c18c900a45c1d864a1c6f7aba75d84f91648a30b7fb641d212",
        "7 MB"),
}

OUTPUTS = {
    "realesr-general": REPO_ROOT / "models" / "realesr-general-x4v3.onnx",
    "pose": REPO_ROOT / "yolov8n-pose.onnx",
}


def _srvgg(torch):
    """realesr-general-x4v3's network (SRVGGNetCompact, BSD-3-Clause, xinntao/Real-ESRGAN).

    Written out here so the export does not need the realesrgan and basicsr
    packages. Layer order matches the published weights.
    """
    nn = torch.nn

    class SRVGGNetCompact(nn.Module):
        def __init__(self, feat=64, convs=32, scale=4):
            super().__init__()
            self.scale = scale
            layers = [nn.Conv2d(3, feat, 3, 1, 1), nn.PReLU(feat)]
            for _ in range(convs):
                layers += [nn.Conv2d(feat, feat, 3, 1, 1), nn.PReLU(feat)]
            layers.append(nn.Conv2d(feat, 3 * scale * scale, 3, 1, 1))
            self.body = nn.ModuleList(layers)
            self.upsampler = nn.PixelShuffle(scale)

        def forward(self, x):
            out = x
            for layer in self.body:
                out = layer(out)
            return self.upsampler(out) + nn.functional.interpolate(
                x, scale_factor=self.scale, mode="nearest")

    return SRVGGNetCompact()


def _export_realesr(weights: Path, dest: Path) -> None:
    import torch

    net = _srvgg(torch)
    state = torch.load(weights, map_location="cpu", weights_only=True)["params"]
    net.load_state_dict(state)
    net.eval()
    torch.onnx.export(
        net, torch.zeros(1, 3, 64, 64), str(dest),
        input_names=["in"], output_names=["out"],
        dynamic_axes={"in": {2: "h", 3: "w"}, "out": {2: "H", 3: "W"}},
        opset_version=17, dynamo=False,
    )


def _export_pose(weights: Path, dest: Path) -> None:
    from ultralytics import YOLO

    made = YOLO(str(weights)).export(format="onnx", imgsz=640)
    shutil.move(made, dest)


_EXPORTERS = {"realesr-general": _export_realesr, "pose": _export_pose}
_NEEDS = {"realesr-general": ("torch", "onnx"), "pose": ("torch", "onnx", "ultralytics")}


def _build(name: str) -> bool:
    """Download the pinned weights into a scratch folder and export them."""
    dest = OUTPUTS[name]
    try:
        for module in _NEEDS[name]:
            __import__(module)
    except ImportError as exc:
        print(f"  {name}: cannot export ({exc}). "
              "Install the tools with: uv sync --extra torch --extra onnx-export")
        return False
    filename, url, sha256, size_hint = SOURCES[name]
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        weights = Path(work) / filename
        if not _download(url, weights, sha256, size_hint):
            return False
        # Export beside the weights, then move, so a failed export never
        # leaves a half written model where the app would load it.
        made = Path(work) / dest.name
        try:
            _EXPORTERS[name](weights, made)
            shutil.move(made, dest)
        except Exception as exc:  # exporters raise many unrelated types
            print(f"  {name}: export failed ({exc})")
            return False
    print(f"  {name}: wrote {dest}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="*", choices=list(SOURCES) + [[]],
                        help=f"Which to build (default: both). Choices: {', '.join(SOURCES)}")
    args = parser.parse_args()
    results = [_build(name) for name in args.models or list(SOURCES)]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
