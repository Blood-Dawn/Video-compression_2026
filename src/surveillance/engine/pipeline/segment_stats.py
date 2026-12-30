"""What was seen during one segment, for the index and the log.

One reason to change: what a segment records.
"""

import json
from collections import Counter

from surveillance.engine.detection.object_filter import storable as _storable_classes, detect_dominant_color, detect_scene_type, _VEHICLE_CLASSES, _PERSON_CLASSES
from surveillance.engine.pipeline.motion_compensation import _match_motion_vectors, _compensate_camera_motion
from surveillance.engine.pipeline.run_settings import _time_of_day_from_mean, _mean_brightness


class _SegmentStats:
    """Running metadata for the segment that is currently open.

    Colors and brightness are running tallies, not per-frame lists: in modes
    1-3 a segment stays open until it has enough buffered frames, which on a
    quiet live camera can mean hours of skipped frames in between.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.all_classes: set = set()      # stored YOLO classes seen
        self.first_seen: dict = {}         # class -> seconds into the segment
        self.colors: Counter = Counter()   # dominant_color label -> samples
        self.motion_vecs: list = []        # (dx, dy) vectors for detect_scene_type
        self.prev_centroids: list = []     # previous frame's centroids
        self.brightness_sum = 0.0
        self.brightness_n = 0
        self.pose_confirmed = 0            # most pose-verified people in one frame
        self.peak_people = 0               # most person regions in one frame
        self.peak_vehicles = 0             # most vehicle regions in one frame

    def note_counts(self, region_labels) -> None:
        """Keep the largest number of separate people and vehicles seen at once.

        ``region_labels`` holds one set of class names per region of a frame.
        People close enough to share a region count once, so these are lower
        bounds.
        """
        names = list(region_labels)
        self.peak_people = max(self.peak_people, sum(1 for n in names if _PERSON_CLASSES & set(n)))
        self.peak_vehicles = max(self.peak_vehicles, sum(1 for n in names if _VEHICLE_CLASSES & set(n)))

    def note_pose(self, confirmed: int) -> None:
        """Keep the most pose-verified people seen in one frame."""
        self.pose_confirmed = max(self.pose_confirmed, confirmed)

    def note_classes(self, labels, t_seconds: float) -> None:
        """Remember stored classes seen in this segment and when each first showed up."""
        for c in _storable_classes(labels):
            self.all_classes.add(c)
            self.first_seen.setdefault(c, round(float(t_seconds), 1))

    def observe_frame(self, frame, regions) -> None:
        # Brightness is sampled on every frame, not only frames with
        # detections, so a quiet daytime segment is still tagged "day".
        self.brightness_sum += _mean_brightness(frame)
        self.brightness_n += 1
        if not regions:
            return
        for r in regions:
            color = detect_dominant_color(frame, r.x, r.y, r.w, r.h)
            if color != "unknown":
                self.colors[color] += 1
        centroids = [(r.x + r.w // 2, r.y + r.h // 2) for r in regions]
        if self.prev_centroids:
            self.motion_vecs.extend(_compensate_camera_motion(
                _match_motion_vectors(centroids, self.prev_centroids)))
        self.prev_centroids = centroids

    def summary(self, target_frames: int, frame_w: int, frame_h: int) -> dict:
        """Keyword arguments for ROIEncoder.finish_segment."""
        classes = self.all_classes
        tod = (_time_of_day_from_mean(self.brightness_sum / self.brightness_n)
               if self.brightness_n else "unknown")
        return dict(
            # Sorted so the stored JSON is stable from run to run.
            object_classes=json.dumps(sorted(classes)) if classes else None,
            # When each class first appeared, in seconds from the start of
            # this clip, so a search result can jump straight to the moment.
            detection_times=(json.dumps(self.first_seen, sort_keys=True)
                             if self.first_seen else None),
            dominant_color=self.colors.most_common(1)[0][0] if self.colors else None,
            scene_type=detect_scene_type(self.motion_vecs, target_frames, frame_w, frame_h),
            time_of_day=tod,
            # At least 1 when the class was seen at all, even if no single
            # frame was counted.
            vehicle_count=max(self.peak_vehicles, int(bool(_VEHICLE_CLASSES & classes))),
            person_count=max(self.peak_people, int(bool(_PERSON_CLASSES & classes))),
            pose_verified_person_count=self.pose_confirmed,
        )
