"""Exclude zones run before classification; no behaviour events in warmup (audit A01-002, A01-007)."""

import surveillance.engine.pipeline.pipeline as pp
from surveillance.engine.pipeline.pipeline import run_pipeline
from surveillance.events import zones_config
from tests.engine.test_pipeline_correctness_s01 import _Encoder, _Source, _frames, _patch


class _CarFilter:
    def __init__(self):
        self.last_detected_classes = {}

    def filter(self, frame, regions):
        self.last_detected_classes = {i: {"car"} for i in range(len(regions))}
        return list(regions)

    def classify_detected_objects(self):
        return "vehicle" if self.last_detected_classes else "unknown"

    def pose_confirmed_count(self):
        return 0

    def reset_suppression(self):
        pass


def _cfg(**over):
    base = {"exclude": [], "lines": [], "zones": [], "loiter_s": 30.0, "class_filter": []}
    base.update(over)
    return base


def _run(monkeypatch, tmp_path, cfg, **kw):
    log = {}

    class _Logging(_Encoder):
        def finish_segment(self, **kwargs):
            log["finish"] = kwargs
            return super().finish_segment(**kwargs)

    _patch(monkeypatch, _frames(6), log)
    monkeypatch.setattr(pp, "ROIEncoder", lambda *a, **k: _Logging(log))
    monkeypatch.setattr(pp, "_build_object_filter", lambda *a, **k: _CarFilter())
    monkeypatch.setattr(zones_config, "load_camera_config", lambda cid: cfg)
    run_pipeline(input_source="dummy.mp4", camera_id="cam_z", output_dir=str(tmp_path),
                 mode="mode0", segment_seconds=60, **kw)
    return log


def test_a_masked_car_never_reaches_the_segment_metadata(monkeypatch, tmp_path):
    log = _run(monkeypatch, tmp_path, _cfg(exclude=[[0.0, 0.0, 1.0, 1.0]]), warmup_frames=0)
    assert log["begin"][0]["object_type"] == "unknown"
    assert log["finish"]["object_classes"] is None


def test_an_unmasked_car_is_still_recorded(monkeypatch, tmp_path):
    log = _run(monkeypatch, tmp_path, _cfg(), warmup_frames=0)
    assert log["finish"]["object_classes"] == '["car"]'


def test_no_event_steps_during_warmup(monkeypatch, tmp_path):
    steps = []

    def spy(engine, append, regions, w, h, t, out, cam, labels=None):
        steps.append(t)
        return True

    monkeypatch.setattr(pp, "_step_events", spy)
    monkeypatch.setattr(_Source, "get_warmup_frames", lambda self, fallback: fallback)
    _run(monkeypatch, tmp_path,
         _cfg(lines=[{"id": "g", "line": [0.5, 0.0, 0.5, 1.0]}]), warmup_frames=4)
    assert len(steps) == 2  # frames 4 and 5 of 6
