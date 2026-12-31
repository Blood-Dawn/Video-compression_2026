"""The label handling behind the VIRAT detector training (no torch needed)."""
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "train"))

import city_frames  # noqa: E402
import eval_detector  # noqa: E402
import virat_frames  # noqa: E402

from surveillance.engine.search import model_files  # noqa: E402
from surveillance.engine.search.object_detector import Found  # noqa: E402
from surveillance.server.services import deep_search  # noqa: E402


def test_teacher_refines_and_fills_labels():
    labelled = [(2, (10, 10, 110, 60))]
    found = [Found("truck", 0.9, (12, 11, 111, 61)),     # same vehicle, finer name
             Found("car", 0.8, (300, 300, 360, 330)),    # parked car VIRAT skipped
             Found("person", 0.3, (500, 100, 520, 160))]  # half seen
    boxes, paint = virat_frames.merge(labelled, found, 1280, 720)
    assert boxes == [("truck", [10, 10, 110, 60]), ("car", [300, 300, 360, 330])]
    assert paint == [(500, 100, 520, 160)]


def test_unsure_box_over_a_label_is_not_painted():
    boxes, paint = virat_frames.merge([(1, (100, 100, 140, 200))],
                                      [Found("person", 0.3, (100, 100, 140, 150))], 1280, 720)
    assert boxes == [("person", [100, 100, 140, 200])]
    assert paint == []


def test_held_out_scoring_counts_hits_and_misses():
    tally = Counter()
    truth = [("vehicle", (0, 0, 100, 100)), ("person", (200, 200, 220, 240))]
    eval_detector.match([Found("car", 0.9, (0, 0, 100, 100))], truth, [], tally)
    out = eval_detector.report(tally, precision=True)
    assert out["vehicle"]["recall"] == 1.0 and out["vehicle"]["precision"] == 1.0
    assert out["person"]["recall"] == 0.0 and out["person"]["recall_far"] == 0.0


def test_exported_weights_stay_visible_to_the_directml_workaround(tmp_path):
    pytest.importorskip("torch")
    onnx = pytest.importorskip("onnx")
    import train_detector

    from surveillance.engine.onnx_directml_fix import vector_weights_as_columns

    make, tensor = onnx.helper.make_node, onnx.helper.make_tensor_value_info
    graph = onnx.helper.make_graph(
        [make("Identity", ["project"], ["shared"]), make("MatMul", ["x", "shared"], ["placed"]),
         make("Reshape", ["placed", "shape"], ["out"])],
        "g", [tensor("x", onnx.TensorProto.FLOAT, [2, 3])],
        [tensor("out", onnx.TensorProto.FLOAT, [2])],
        [onnx.helper.make_tensor("project", onnx.TensorProto.FLOAT, [3], [1.0, 2.0, 3.0]),
         onnx.helper.make_tensor("shape", onnx.TensorProto.INT64, [1], [2])])
    path = tmp_path / "model.onnx"
    onnx.save(onnx.helper.make_model(graph), str(path))
    assert vector_weights_as_columns(path.read_bytes()) is None    # hidden behind Identity

    train_detector.inline_shared_weights(path)
    assert [node.op_type for node in onnx.load(str(path)).graph.node] == ["MatMul", "Reshape"]
    assert vector_weights_as_columns(path.read_bytes()) is not None


def test_coco_picks_only_shippable_street_photos():
    data = {"images": [{"id": 1, "license": 4}, {"id": 2, "license": 1}, {"id": 3, "license": 4}],
            "annotations": [
                {"image_id": i, "category_id": c, "bbox": [1, 2, 10, 20], "iscrowd": crowd}
                for i, c, crowd in [(1, 10, 0), (1, 1, 0), (1, 3, 1), (2, 10, 0), (3, 1, 0)]]}
    picked = city_frames.coco_pick(data, 10, {4, 5})
    assert [(image["id"], boxes, crowd) for image, boxes, crowd in picked] == [
        (1, [["person", 1, 2, 11, 22]], [[1, 2, 11, 22]])]


def test_city_frames_replace_their_earlier_run(tmp_path):
    (tmp_path / "train.json").write_text('[{"image": "train/a.jpg"}, {"image": "city/old.jpg"}]')
    assert city_frames.add_to_train(tmp_path, [{"image": "coco/new.jpg"}]) == 2
    assert "old" not in (tmp_path / "train.json").read_text()


def test_a_person_that_never_moves_on_a_road_camera_is_furniture():
    sign = (100, 100, 120, 160)
    frames = [[Found("person", 0.8 if n % 2 else 0.3, sign),
               Found("person", 0.9, (200 + 90 * n, 300, 230 + 90 * n, 380)),   # walking
               Found("car", 0.9, (500, 500, 600, 560))]                         # parked
              for n in range(6)]
    kept = city_frames.without_furniture(frames)
    assert [[f.name for f in frame] for frame in kept] == [["person", "car"]] * 6
    assert all(f.box != sign for frame in kept for f in frame)


def test_too_few_frames_to_call_anything_furniture():
    frames = [[Found("person", 0.9, (100, 100, 120, 160))]] * 2
    assert city_frames.without_furniture(frames) == frames


def test_people_with_the_stock_models_are_offered_the_vehicle_model(tmp_path, monkeypatch):
    monkeypatch.setenv("SVCS_SEARCH_MODEL_DIR", str(tmp_path))
    for name in [*model_files.FILES, model_files.DETECTOR_FILE]:
        (tmp_path / name).write_bytes(b"x")
    assert deep_search.upgrade_available()
    assert deep_search.missing_mb() == model_files.VEHICLE_BYTES // 1_000_000
    (tmp_path / model_files.VEHICLE_DETECTOR_FILE).write_bytes(b"x")
    assert not deep_search.upgrade_available() and deep_search.missing_mb() == 0
