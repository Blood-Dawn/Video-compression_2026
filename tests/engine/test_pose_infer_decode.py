"""YoloPoseOnnxDetector.infer with a fake ONNX session, so no model file is needed."""
import numpy as np
import pytest

from surveillance.engine.detection.pose_onnx_backend import YoloPoseOnnxDetector


class _Session:
    def __init__(self, out=None, error=None):
        self.out, self.error = out, error

    def run(self, *_a, **_k):
        if self.error:
            raise self.error
        return [self.out]


def _detector(session):
    d = object.__new__(YoloPoseOnnxDetector)
    d._available = True
    d._session = session
    d._input_name = "images"
    d.imgsz = 640
    d.confidence = 0.25
    d.iou = 0.45
    d._inference_error_logged = False
    return d


def _prediction(n=1, score=0.9):
    pred = np.zeros((1, 56, n), dtype=np.float32)
    pred[0, 0], pred[0, 1] = 320, 320          # box centre on the letterbox canvas
    pred[0, 2], pred[0, 3] = 100, 200
    pred[0, 4] = score
    pred[0, 5::3] = 300                         # keypoint x
    pred[0, 6::3] = 310                         # keypoint y
    pred[0, 7::3] = 0.8                         # keypoint visibility
    return pred


IMG = np.zeros((480, 640, 3), dtype=np.uint8)


def test_confident_candidate_becomes_a_detection_in_frame_coordinates():
    dets = _detector(_Session(_prediction())).infer(IMG)
    assert len(dets) == 1
    x1, y1, x2, y2 = dets[0].xyxy
    assert 0 <= x1 < x2 <= 640 and 0 <= y1 < y2 <= 480
    assert len(dets[0].keypoints) == 17
    assert dets[0].score == pytest.approx(0.9, abs=1e-6)


def test_low_confidence_and_wrong_shapes_give_nothing():
    assert _detector(_Session(_prediction(score=0.1))).infer(IMG) == []
    assert _detector(_Session(np.zeros((1, 10, 5), dtype=np.float32))).infer(IMG) == []


def test_normalized_coordinates_are_scaled_up():
    pred = _prediction()
    pred[0, 0:4, 0] = [0.5, 0.5, 0.1, 0.3]
    pred[0, 5::3] = 0.5
    pred[0, 6::3] = 0.5
    dets = _detector(_Session(pred)).infer(IMG)
    assert len(dets) == 1 and dets[0].xyxy[2] > dets[0].xyxy[0]


def test_session_failure_returns_empty_and_logs_once(caplog):
    d = _detector(_Session(error=RuntimeError("boom")))
    with caplog.at_level("DEBUG"):
        assert d.infer(IMG) == []
        assert d.infer(IMG) == []
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1 and d._inference_error_logged
