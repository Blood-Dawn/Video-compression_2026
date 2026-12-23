"""People and vehicle counts saved with each clip."""
from surveillance.engine.pipeline.pipeline import _SegmentStats


def _summary(stats):
    return stats.summary(target_frames=1, frame_w=640, frame_h=360)


def test_counts_are_the_most_seen_in_one_frame():
    stats = _SegmentStats()
    for frame in ([{"person"}, {"person"}, {"person", "car"}], [{"person"}, {"truck"}]):
        for names in frame:
            stats.note_classes(names, 1.0)
        stats.note_counts(frame)
    assert _summary(stats)["person_count"] == 3
    assert _summary(stats)["vehicle_count"] == 1


def test_a_class_seen_without_a_frame_count_still_counts_once():
    stats = _SegmentStats()
    stats.note_classes({"car", "truck"}, 0.0)
    assert _summary(stats)["vehicle_count"] == 1
    assert _summary(stats)["person_count"] == 0
