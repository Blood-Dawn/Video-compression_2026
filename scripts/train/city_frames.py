#!/usr/bin/env python3
"""Add city scenes to the training frames made by virat_frames.py.

VIRAT is mostly campus and parking lots, and a detector taught only on it took
street lamps and traffic lights for people. Two kinds of frames fix that, both
limited to sources a shipped model may be trained on:

* COCO photos labelled by people, only those under CC BY, CC BY-SA or with no
  known restrictions, and only ones with street furniture in them.
* Frames of openly licensed city footage (CC BY), labelled by the teacher model.
  Frames with nothing in them are kept: they show what is not a car or a person.
  On a fixed road camera (``--road``) the teacher takes some posts and signs for
  people, so a "person" that stays put through the clip is left unlabelled.

    python scripts/train/city_frames.py --data data --teacher dfine_x.onnx \
        --footage meva=D:/meva humynlabs=D:/humynlabs \
        --road TAG ... \
        --coco annotations/instances_train2017.json --coco-val annotations/instances_val2017.json

Writes into ``--data``: adds to train.json and makes val_coco.json.
"""
from __future__ import annotations

import argparse
import json
import random
import urllib.request
from collections import defaultdict
from itertools import islice
from pathlib import Path

import cv2
from virat_frames import MAYBE, merge, sample

from surveillance.engine.search.object_detector import DFineDetector
from surveillance.engine.search.tracks import iou

# COCO category id -> the detector's name for it.
COCO_NAMES = {1: "person", 2: "bicycle", 3: "car", 4: "motorcycle", 6: "bus", 8: "truck",
              17: "cat", 18: "dog"}
_STREET = {10, 11, 13, 14}      # traffic light, fire hydrant, stop sign, parking meter
_SHIPPABLE = {4, 5, 7, 8}       # CC BY, CC BY-SA, no known restrictions, US government
_PICTURES = {".jpg", ".jpeg", ".png"}
_VIDEOS = {".mp4", ".avi", ".mov", ".mkv"}
_GREY = (114, 114, 114)


def coco_pick(data: dict, count: int, licences: set[int] | None, seed: int = 0):
    """[(image, boxes, crowd boxes)] for street photos, at most ``count``."""
    objects = defaultdict(list)
    for item in data["annotations"]:
        objects[item["image_id"]].append(item)
    picked = []
    for image in data["images"]:
        items = objects.get(image["id"], [])
        if licences is not None and image.get("license") not in licences:
            continue
        if not any(i["category_id"] in _STREET for i in items):
            continue
        boxes, crowd = [], []
        for item in items:
            name = COCO_NAMES.get(item["category_id"])
            x, y, w, h = item["bbox"]
            box = [int(x), int(y), int(x + w), int(y + h)]
            if name and item.get("iscrowd"):
                crowd.append(box)
            elif name and w >= 3 and h >= 3:
                boxes.append([name, *box])
        picked.append((image, boxes, crowd))
    random.Random(seed).shuffle(picked)
    return picked[:count]


def coco_frames(annotations: Path, out: Path, folder: str, count: int,
                licences: set[int] | None, paint_crowds: bool) -> list[dict]:
    data = json.loads(annotations.read_text(encoding="utf-8"))
    (out / folder).mkdir(parents=True, exist_ok=True)
    records = []
    for image, boxes, crowd in coco_pick(data, count, licences):
        name = f"{folder}/{image['file_name']}"
        if not (out / name).is_file():
            try:
                urllib.request.urlretrieve(image["coco_url"], out / name)
            except OSError as error:
                print(f"skipped {image['file_name']}: {error}", flush=True)
                continue
        picture = cv2.imread(str(out / name))
        if picture is None:
            continue
        if paint_crowds and crowd:
            for x1, y1, x2, y2 in crowd:
                cv2.rectangle(picture, (x1, y1), (x2, y2), _GREY, -1)
            cv2.imwrite(str(out / name), picture)
        record = {"image": name, "width": picture.shape[1], "height": picture.shape[0],
                  "boxes": boxes}
        if not paint_crowds:
            record["ignore"] = crowd
        records.append(record)
    return records


def pictures_of(path: Path, every: float):
    """(suffix, picture) from one video or still."""
    if path.suffix.lower() in _VIDEOS:
        for number, frame in sample(path, every):
            yield f"{number:06d}", frame
    elif path.suffix.lower() in _PICTURES:
        picture = cv2.imread(str(path))
        if picture is not None:
            yield "still", picture


def without_furniture(frames: list, share: float = 0.5) -> list:
    """Each frame's detections less any "person" seen in one spot in ``share`` of them.

    ``frames`` holds one fixed camera clip. Under three sightings proves nothing.
    """
    people = [[f.box for f in frame if f.name == "person"] for frame in frames]
    need = max(share * len(frames), 3)

    def stays(box) -> bool:
        return sum(any(iou(box, other) >= 0.5 for other in boxes) for boxes in people) >= need

    return [[f for f in frame if f.name != "person" or not stays(f.box)] for frame in frames]


def footage_frames(tag: str, root: Path, out: Path, teacher, every: float,
                   quota: int, road: bool = False) -> list[dict]:
    files = sorted(p for p in root.rglob("*") if p.suffix.lower() in _PICTURES | _VIDEOS)
    if not files:
        raise FileNotFoundError(f"{root}: no videos or pictures")
    (out / "city").mkdir(parents=True, exist_ok=True)
    random.Random(0).shuffle(files)
    each = max(quota // len(files), 1)
    records: list[dict] = []
    for index, path in enumerate(files):
        room = min(each, quota - len(records))
        clip = list(islice(pictures_of(path, every), room))
        seen = [teacher.infer(frame) for _, frame in clip]
        if road:
            seen = without_furniture(seen)
        for (suffix, frame), found in zip(clip, seen):
            height, width = frame.shape[:2]
            boxes, paint = merge([], found, width, height)
            for x1, y1, x2, y2 in paint:
                cv2.rectangle(frame, (x1, y1), (x2, y2), _GREY, -1)
            name = f"city/{tag}_{index:04d}_{suffix}.jpg"
            cv2.imwrite(str(out / name), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
            records.append({"image": name, "width": width, "height": height,
                            "boxes": [[n, *map(int, box)] for n, box in boxes]})
    print(f"{tag}: {len(records)} frames from {len(files)} files", flush=True)
    return records


def add_to_train(out: Path, records: list[dict]) -> int:
    """Add to train.json, replacing what an earlier run of this script added."""
    path = out / "train.json"
    kept = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    kept = [r for r in kept if not r["image"].startswith(("city/", "coco/"))]
    path.write_text(json.dumps(kept + records), encoding="utf-8")
    return len(kept) + len(records)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--teacher", type=Path, help="needed with --footage")
    parser.add_argument("--footage", nargs="*", default=[], help="tag=folder of videos or stills")
    parser.add_argument("--road", nargs="*", default=[],
                        help="footage tags that are fixed road cameras")
    parser.add_argument("--per-source", type=int, default=600)
    parser.add_argument("--every", type=float, default=2.0, help="seconds between video frames")
    parser.add_argument("--coco", type=Path, help="instances_train2017.json")
    parser.add_argument("--coco-images", type=int, default=5000)
    parser.add_argument("--coco-val", type=Path, help="instances_val2017.json, for scoring")
    args = parser.parse_args()
    args.data.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []
    if args.coco:
        records += coco_frames(args.coco, args.data, "coco", args.coco_images, _SHIPPABLE, True)
        print(f"coco: {len(records)} photos", flush=True)
    if args.footage:
        if not args.teacher:
            parser.error("--footage needs --teacher")
        teacher = DFineDetector(args.teacher, confidence=MAYBE)
        for entry in args.footage:
            tag, root = entry.split("=", 1)
            records += footage_frames(tag, Path(root), args.data, teacher, args.every,
                                      args.per_source, tag in args.road)
    print(f"added {len(records)}, train.json now holds {add_to_train(args.data, records)}")
    if args.coco_val:
        val = coco_frames(args.coco_val, args.data, "coco_val", 2000, None, False)
        (args.data / "val_coco.json").write_text(json.dumps(val), encoding="utf-8")
        print(f"val_coco: {len(val)} photos")


if __name__ == "__main__":
    main()
