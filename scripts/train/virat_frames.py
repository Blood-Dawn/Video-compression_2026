#!/usr/bin/env python3
"""Turn VIRAT ground videos and their labels into training frames.

VIRAT leaves many parked cars and some people unlabelled, and a detector taught
on that learns to ignore them. A larger teacher model fills the gaps: what it is
sure about becomes a label, and what it half sees is painted over so it counts
neither way.

    python scripts/train/virat_frames.py --virat D:/virat --teacher dfine_x.onnx --out data/virat_train

``--virat`` is searched for the .mp4 files and the *.viratdata.objects.txt files.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import cv2

from surveillance.engine.search.object_detector import DFineDetector

# Whole cameras kept out of training, so the score is on places the model has not seen.
HELD_OUT = ("0102", "0503")
# VIRAT object type -> names the teacher may refine it to; the first is the fallback.
KINDS = {1: ("person",), 2: ("car", "truck", "bus"), 3: ("truck", "bus", "car"),
         5: ("bicycle", "motorcycle")}
SURE, MAYBE = 0.5, 0.25
_GREY = (114, 114, 114)


def overlap(a, b) -> tuple[float, float]:
    """(IoU, share of the smaller box that is covered)."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0, 0.0
    inter = w * h
    area_a, area_b = (a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])
    return inter / (area_a + area_b - inter), inter / max(min(area_a, area_b), 1)


def _labelled_boxes(labelled, found, width: int, height: int):
    """VIRAT's own boxes, renamed to the teacher's finer kind where they agree."""
    boxes, used = [], set()
    for kind, box in labelled:
        names = KINDS.get(kind)
        if names is None:
            continue
        box = [max(box[0], 0), max(box[1], 0), min(box[2], width), min(box[3], height)]
        if box[2] - box[0] < 4 or box[3] - box[1] < 4:
            continue
        best, pick = 0.5, None
        for i, item in enumerate(found):
            value = overlap(box, item.box)[0]
            if i not in used and item.name in names and value >= best:
                best, pick = value, i
        if pick is not None:
            used.add(pick)
        boxes.append((names[0] if pick is None else found[pick].name, box))
    return boxes, used


def _known(item, boxes) -> bool:
    """A second, partial box on something already labelled is not a new object."""
    for name, box in boxes:
        iou, covered = overlap(item.box, box)
        if iou > 0.5 or (name == item.name and covered > 0.85):
            return True
    return False


def merge(labelled, found, width: int, height: int):
    """One frame's (name, box) labels plus the boxes to paint over.

    ``labelled`` is [(virat_type, box)], ``found`` the teacher's detections.
    """
    boxes, used = _labelled_boxes(labelled, found, width, height)
    unsure = []
    for i, item in enumerate(found):
        if i in used or _known(item, boxes):
            continue
        if item.score >= SURE:
            boxes.append((item.name, list(item.box)))
        else:
            unsure.append(item.box)
    # Judged last, so no box added above can end up painted over.
    paint = [p for p in unsure if all(overlap(p, box)[1] < 0.3 for _, box in boxes)]
    return boxes, paint


def read_labels(path: Path, frames: set[int] | None = None) -> dict[int, list]:
    out = defaultdict(list)
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            parts = line.split()
            if len(parts) < 8:
                continue
            _, _, frame, x, y, w, h, kind = (int(float(v)) for v in parts[:8])
            if frames is None or frame in frames:
                out[frame].append((kind, (x, y, x + w, y + h)))
    return out


def scene_of(name: str) -> str:
    return name[len("VIRAT_S_"):][:4]


def find_clips(root: Path) -> dict[str, list[tuple[Path, Path]]]:
    """scene -> [(video, labels)] for every video that has a readable label file."""
    labels = {p.name.split(".")[0]: p for p in root.rglob("*.viratdata.objects.txt") if p.is_file()}
    scenes = defaultdict(list)
    for video in sorted(root.rglob("VIRAT_S_*.mp4")):
        if video.stem in labels:
            scenes[scene_of(video.stem)].append((video, labels[video.stem]))
    return scenes


def sample(video: Path, every: float):
    """(frame number, picture) every ``every`` seconds."""
    capture = cv2.VideoCapture(str(video))
    step = max(int(round((capture.get(cv2.CAP_PROP_FPS) or 30) * every)), 1)
    number = 0
    try:
        while capture.grab():
            if number % step == 0:
                ok, frame = capture.retrieve()
                if ok:
                    yield number, frame
            number += 1
    finally:
        capture.release()


def _record(frame, labels, split: str, name: str, teacher) -> dict | None:
    """Label one frame, painting over what is only half seen. None when it is empty."""
    height, width = frame.shape[:2]
    if split == "train":
        boxes, paint = merge(labels, teacher.infer(frame), width, height)
        for x1, y1, x2, y2 in paint:
            cv2.rectangle(frame, (x1, y1), (x2, y2), _GREY, -1)
    else:   # scored against people's labels only, never the teacher's
        boxes = merge(labels, [], width, height)[0]
    if not boxes:
        return None
    return {"image": f"{split}/{name}", "width": width, "height": height,
            "boxes": [[n, *map(int, box)] for n, box in boxes]}


def _from_clip(video: Path, label_file: Path, split: str, out: Path, teacher,
               every: float, limit: int) -> list[dict]:
    labelled = read_labels(label_file)
    records: list[dict] = []
    for number, frame in sample(video, every):
        if len(records) >= limit:
            break
        if number not in labelled:
            continue
        name = f"{video.stem}_{number:06d}.jpg"
        record = _record(frame, labelled[number], split, name, teacher)
        if record:
            cv2.imwrite(str(out / split / name), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
            records.append(record)
    return records


def build(root: Path, out: Path, teacher, every: float, per_scene: int) -> dict[str, list]:
    splits: dict[str, list] = {"train": [], "val": []}
    for scene, clips in sorted(find_clips(root).items()):
        split = "val" if scene in HELD_OUT else "train"
        quota = per_scene // 3 if split == "val" else per_scene
        # Spread the quota over the clips rather than draining the first one.
        each = max(quota // len(clips), 4)
        taken: list[dict] = []
        for video, label_file in clips:
            if len(taken) >= quota:
                break
            limit = min(each, quota - len(taken))
            taken += _from_clip(video, label_file, split, out, teacher, every, limit)
        splits[split] += taken
        print(f"scene {scene} ({split}): {len(taken)} frames from {len(clips)} clips", flush=True)
    return splits


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--virat", type=Path, required=True)
    parser.add_argument("--teacher", type=Path, required=True, help="D-FINE-L or X ONNX file")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--every", type=float, default=3.0, help="seconds between frames")
    parser.add_argument("--per-scene", type=int, default=500)
    args = parser.parse_args()
    for split in ("train", "val"):
        (args.out / split).mkdir(parents=True, exist_ok=True)
    teacher = DFineDetector(args.teacher, confidence=MAYBE)
    splits = build(args.virat, args.out, teacher, args.every, args.per_scene)
    for split, records in splits.items():
        (args.out / f"{split}.json").write_text(json.dumps(records), encoding="utf-8")
        print(f"{split}: {len(records)} frames, {sum(len(r['boxes']) for r in records)} boxes")


if __name__ == "__main__":
    main()
