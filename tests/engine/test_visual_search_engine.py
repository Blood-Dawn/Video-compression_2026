"""Frame picking, tokenizer and model download for search by picture."""
import hashlib
import json

import numpy as np
import pytest

from surveillance.engine.search import model_files
from surveillance.engine.search.embed_model import preprocess
from surveillance.engine.search.tokenizer import MAX_TOKENS, Tokenizer
from surveillance.engine.search.frames import crops_for


def _scene(box_at=None):
    frame = np.full((360, 640, 3), 90, dtype=np.uint8)
    if box_at is not None:
        frame[160:200, box_at:box_at + 60] = (0, 0, 255)
    return frame


def test_still_clip_keeps_one_full_frame_and_the_tiles():
    crops = crops_for([(float(t), _scene()) for t in range(0, 20, 2)])
    assert len(crops) == 7
    assert sum(c.box is None for c in crops) == 1


def test_something_moving_gets_its_own_close_crop():
    frames = [(0.0, _scene()), (2.0, _scene()), (4.0, _scene(300)), (6.0, _scene()), (8.0, _scene())]
    close = [c for c in crops_for(frames) if c.seconds == 4.0 and c.box is not None]
    assert close
    # The crop is mostly around the object, not the whole frame.
    left, top, width, height = close[0].box
    assert width < 0.5 and left < 330 / 640 < left + width
    assert (close[0].image[:, :, 2] > 200).any()


def test_each_detected_object_gets_a_crop():
    class Detector:
        def infer(self, frame):
            return [type("D", (), {"xyxy": (600, 10, 640, 30)})()]

    crops = crops_for([(0.0, _scene())], Detector())
    left, top, width, height = crops[-1].box
    assert left + width <= 1.0 and top >= 0.0 and width < 0.2
    assert crops[-1].image.shape[0] == crops[-1].image.shape[1]


def test_no_frames_means_no_crops():
    assert crops_for([]) == []


def test_preprocess_keeps_the_edges_of_a_wide_frame():
    frame = np.zeros((100, 400, 3), dtype=np.uint8)
    frame[:, :20] = 255
    out = preprocess(frame)
    assert out.shape == (3, 224, 224)
    assert out[0, 112, 3] > 0.9   # the bright left edge survived the resize


def _tokenizer(tmp_path):
    words = ["<pad>", "c", "a", "r", "9", "\u2581", "ca", "car", "\u25819", "<0xC3>", "<0xA9>"]
    data = {"added_tokens": [{"id": 11, "content": "<eos>"}],
            "model": {"vocab": {w: i for i, w in enumerate(words)},
                      "merges": [["c", "a"], ["ca", "r"], "\u2581 9"]}}
    (tmp_path / "tokenizer.json").write_text(json.dumps(data), encoding="utf-8")
    return Tokenizer(tmp_path / "tokenizer.json")


def test_tokenizer_applies_merges_in_rank_order_then_ends_and_pads(tmp_path):
    ids = _tokenizer(tmp_path).encode("  CAR   9 ")
    assert ids[:4] == [7, 8, 11, 0]
    assert len(ids) == MAX_TOKENS


def test_tokenizer_spells_unknown_characters_as_bytes_and_cuts_long_text(tmp_path):
    tokenizer = _tokenizer(tmp_path)
    assert tokenizer.encode("\u00e9")[:3] == [9, 10, 11]
    long = tokenizer.encode("car " * 200)
    assert len(long) == MAX_TOKENS and long[-1] == 11


def _serve(monkeypatch, tmp_path, content: bytes, expected: bytes):
    source = tmp_path / "remote.bin"
    source.write_bytes(content)
    monkeypatch.setattr(model_files, "FILES",
                        {"a.onnx": ("remote.bin", len(content), hashlib.sha256(expected).hexdigest())})
    monkeypatch.setattr(model_files, "_REPO", tmp_path.as_uri())
    monkeypatch.setattr(model_files, "REVISION", ".")


def test_download_keeps_a_file_that_matches_its_hash(monkeypatch, tmp_path):
    _serve(monkeypatch, tmp_path, b"weights", b"weights")
    folder = model_files.download(tmp_path / "models")
    assert (folder / "a.onnx").read_bytes() == b"weights"
    assert model_files.installed(folder)


def test_download_drops_a_file_that_does_not_match(monkeypatch, tmp_path):
    _serve(monkeypatch, tmp_path, b"tampered", b"weights")
    with pytest.raises(ValueError, match="SHA-256"):
        model_files.download(tmp_path / "models")
    assert list((tmp_path / "models").iterdir()) == []
