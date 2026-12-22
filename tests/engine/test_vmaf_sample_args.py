"""NVENC sample encodes use -cq, not -crf (audit A03-009)."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from surveillance.engine.compression import vmaf_target


@pytest.mark.parametrize("codec", ["h264_nvenc", "hevc_nvenc", "av1_nvenc"])
def test_nvenc_sample_uses_cq_and_no_crf(monkeypatch, tmp_path, codec):
    seen = []
    monkeypatch.setattr(vmaf_target.subprocess, "run",
                        lambda args, **k: seen.append(args) or SimpleNamespace(returncode=1))
    vmaf_target._encode_sample(Path("s.mp4"), 28, codec, "veryfast", tmp_path / "d.mp4")
    args = seen[0]
    assert "-cq" in args and "-crf" not in args
    assert args[args.index("-preset") + 1] == "p4"


def test_software_sample_keeps_crf(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(vmaf_target.subprocess, "run",
                        lambda args, **k: seen.append(args) or SimpleNamespace(returncode=1))
    vmaf_target._encode_sample(Path("s.mp4"), 28, "libx264", "veryfast", tmp_path / "d.mp4")
    assert "-crf" in seen[0] and "-cq" not in seen[0]
