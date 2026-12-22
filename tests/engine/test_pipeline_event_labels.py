"""The pipeline passes detected classes to the event engine (audit A04-001)."""

from types import SimpleNamespace

from surveillance.engine.pipeline import pipeline as pl
from surveillance.events.track_events import EventEngine


def _run(class_filter, label):
    engine = EventEngine(lines=[{"id": "gate", "line": (0.5, 0.0, 0.5, 1.0)}],
                         class_filter=class_filter)
    out = []
    appended = lambda d, events, camera_id: out.extend(events)  # noqa: E731
    for x in (38, 43, 48, 53, 58):
        r = SimpleNamespace(x=x, y=40, w=10, h=10)
        assert pl._step_events(engine, appended, [r], 100, 100, x / 100, "d", "cam",
                               {id(r): label})
    return out


def test_person_filter_fires_for_a_person_label():
    events = _run(["person"], "person")
    assert [e["label"] for e in events] == ["person"]


def test_car_filter_ignores_a_person():
    assert _run(["car"], "person") == []


def test_multi_class_label_prefers_the_filtered_class():
    events = _run(["person"], "car, person")
    assert events and events[0]["label"] == "person"
