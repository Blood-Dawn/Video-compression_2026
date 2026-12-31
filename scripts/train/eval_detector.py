#!/usr/bin/env python3
"""Score detectors exactly as Deep search runs them, side by side.

    python scripts/train/eval_detector.py --val data/virat_train --mot MOT17/train \
        stock=dfine_m_obj2coco.onnx trained=runs/virat/dfine_m_virat.onnx

VIRAT's held out cameras give recall only, because their labels are incomplete.
MOT17 (people) gives recall and precision on footage the training never saw, and
COCO street photos (val_coco.json from city_frames.py) do the same for both.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

import cv2

from surveillance.engine.search.object_detector import DFineDetector
from surveillance.engine.search.tracks import VEHICLES, iou


def kind(name: str) -> str | None:
    if name == "person":
        return "person"
    return "vehicle" if name in VEHICLES or name == "bicycle" else None


def match(found, truth, ignore, tally: Counter) -> None:
    """Count one picture. ``truth`` is [(kind, box)], ``ignore`` boxes cost nothing."""
    used: set[int] = set()
    for item in sorted(found, key=lambda f: f.score, reverse=True):
        group = kind(item.name)
        if group is None:
            continue
        best, pick = 0.5, None
        for i, (want, box) in enumerate(truth):
            value = iou(item.box, box)
            if i not in used and want == group and value >= best:
                best, pick = value, i
        if pick is not None:
            used.add(pick)
            tally[group, "hit"] += 1
            tally[group, "said"] += 1
        elif not any(iou(item.box, box) >= 0.5 for box in ignore):
            tally[group, "said"] += 1
    for i, (group, box) in enumerate(truth):
        size = "far" if box[3] - box[1] < 48 else "near"
        tally[group, "all"] += 1
        tally[group, "all", size] += 1
        if i in used:
            tally[group, "got", size] += 1


def listed_pictures(root: Path, listing: str):
    for record in json.loads((root / listing).read_text(encoding="utf-8")):
        truth = [(kind(n), tuple(box)) for n, *box in record["boxes"] if kind(n)]
        yield root / record["image"], truth, [tuple(box) for box in record.get("ignore", [])]


def mot_pictures(root: Path, step: int = 30):
    """MOT17 sequences: visible pedestrians count, look-alikes are ignored."""
    for gt in sorted(root.glob("*FRCNN/gt/gt.txt")):
        frames = defaultdict(lambda: ([], []))
        for line in gt.read_text().splitlines():
            v = line.split(",")
            number, (x, y, w, h) = int(v[0]), map(float, v[2:6])
            counted, cls, visible = int(v[6]), int(v[7]), float(v[8])
            box = (x, y, x + w, y + h)
            truth, ignore = frames[number]
            if cls == 1 and counted and visible >= 0.25:
                truth.append(("person", box))
            elif cls in (1, 2, 7, 8, 12):
                ignore.append(box)
        for number in sorted(frames)[::step]:
            truth, ignore = frames[number]
            yield gt.parent.parent / "img1" / f"{number:06d}.jpg", truth, ignore


def score(detector, pictures) -> Counter:
    tally: Counter = Counter()
    for path, truth, ignore in pictures:
        image = cv2.imread(str(path))
        if image is None:
            raise FileNotFoundError(path)
        match(detector.infer(image), truth, ignore, tally)
    return tally


def report(tally: Counter, precision: bool) -> dict:
    out = {}
    for group in ("vehicle", "person"):
        total = tally[group, "all"]
        if not total:
            continue
        row = {"labelled": total,
               "recall": round((tally[group, "got", "far"] + tally[group, "got", "near"]) / total, 3)}
        for size in ("far", "near"):
            if tally[group, "all", size]:
                row[f"recall_{size}"] = round(tally[group, "got", size] / tally[group, "all", size], 3)
        if precision:
            row["precision"] = round(tally[group, "hit"] / max(tally[group, "said"], 1), 3)
        out[group] = row
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("models", nargs="+", help="name=detector.onnx")
    parser.add_argument("--val", type=Path, help="folder made by virat_frames.py")
    parser.add_argument("--mot", type=Path, help="MOT17/train folder")
    parser.add_argument("--confidence", type=float, nargs="+", default=[0.5])
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    results = {}
    for entry in args.models:
        name, path = entry.split("=", 1)
        for confidence in args.confidence:
            detector = DFineDetector(path, confidence=confidence)
            row = results[f"{name}@{confidence}"] = {}
            if args.val:
                held_out = listed_pictures(args.val, "val.json")
                row["virat_held_out"] = report(score(detector, held_out), False)
            if args.val and (args.val / "val_coco.json").is_file():
                photos = listed_pictures(args.val, "val_coco.json")
                row["coco_street"] = report(score(detector, photos), True)
            if args.mot:
                row["mot17"] = report(score(detector, mot_pictures(args.mot)), True)
            print(f"{name}@{confidence}", json.dumps(row), flush=True)
    if args.json:
        args.json.write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
