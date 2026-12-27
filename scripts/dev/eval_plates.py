"""
Score the ONNX plate reader on a locally downloaded RodoSol-ALPR copy.

The dataset is licensed for academic, non-commercial use (Laroca et al.,
VISAPP 2022), so it is never part of this repository. Point --data at your copy.

    python scripts/dev/eval_plates.py --data <RodoSol folder> \
        --detector yolo-v9-t-384-license-plate-end2end \
        --ocr cct-xs-v1-global-model --limit 800

For every picture the plate is found and read, and the result is compared with
the annotation. --scale shrinks the picture first, to see how the reader holds
up when plates are small.
"""

from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
from fast_plate_ocr import LicensePlateRecognizer
from open_image_models import LicensePlateDetector


def load_split(root: Path, split: str, limit: int | None) -> list[Path]:
    """Image paths of one official split, evenly spread over the four groups."""
    groups: dict[str, list[Path]] = defaultdict(list)
    for line in (root / "split.txt").read_text().split():
        relative, name = line.split(";")
        if name == split:
            path = root / relative
            groups[path.parent.name].append(path)
    if limit:
        each = max(1, limit // len(groups))
        for name, paths in groups.items():
            step = max(1, len(paths) // each)
            groups[name] = paths[::step][:each]
    return [path for name in sorted(groups) for path in groups[name]]


def load_annotation(image_path: Path) -> tuple[str, np.ndarray]:
    """(plate text, four corners) from the text file beside a picture."""
    fields = dict(line.split(": ", 1) for line in
                  image_path.with_suffix(".txt").read_text().splitlines() if line)
    corners = np.array([[int(v) for v in point.split(",")]
                        for point in fields["corners"].split()], dtype=np.float32)
    return fields["plate"].strip().upper(), corners


def box_of(corners: np.ndarray) -> tuple[float, float, float, float]:
    return (*corners.min(axis=0), *corners.max(axis=0))


def iou(a, b) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def read_text(ocr: LicensePlateRecognizer, crop: np.ndarray) -> str:
    # The library takes arrays as they are, and OpenCV pictures are BGR.
    code = cv2.COLOR_BGR2GRAY if ocr.config.image_color_mode == "grayscale" else cv2.COLOR_BGR2RGB
    crop = cv2.cvtColor(crop, code)
    found = ocr.run(crop)
    return found[0].plate.upper() if found else ""


def evaluate(paths: list[Path], detector, ocr, scale: float) -> dict:
    totals: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    start = time.perf_counter()
    for path in paths:
        image = cv2.imread(str(path))
        truth, corners = load_annotation(path)
        if scale != 1.0:
            image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            corners = corners * scale
        target = box_of(corners)

        found = False
        end_to_end = False
        for detection in detector.predict(image) or []:
            box = detection.bounding_box
            if iou((box.x1, box.y1, box.x2, box.y2), target) >= 0.5:
                found = True
                crop = image[max(0, box.y1):box.y2, max(0, box.x1):box.x2]
                end_to_end = crop.size > 0 and read_text(ocr, crop) == truth
                break

        x1, y1, x2, y2 = (int(v) for v in target)
        from_true_box = read_text(ocr, image[max(0, y1):y2 + 1, max(0, x1):x2 + 1]) == truth

        for group in (path.parent.name, "all"):
            row = totals[group]
            row["n"] += 1
            row["found"] += found
            row["end_to_end"] += end_to_end
            row["ocr_on_true_box"] += from_true_box

    result = {group: {"n": row["n"], **{key: round(100 * row[key] / row["n"], 2)
                      for key in ("found", "end_to_end", "ocr_on_true_box")}}
              for group, row in totals.items()}
    result["ms_per_image"] = round(1000 * (time.perf_counter() - start) / max(1, len(paths)), 1)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--split", default="validation",
                        choices=("training", "validation", "testing"))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--detector", default="yolo-v9-t-384-license-plate-end2end")
    parser.add_argument("--ocr", default="cct-xs-v1-global-model",
                        help="hub model name, or a path to an .onnx file")
    parser.add_argument("--ocr-config", type=Path, help="plate config for a local .onnx file")
    parser.add_argument("--conf", type=float, default=0.25)
    args = parser.parse_args()

    detector = LicensePlateDetector(args.detector, conf_thresh=args.conf)
    if args.ocr.endswith(".onnx"):
        ocr = LicensePlateRecognizer(onnx_model_path=args.ocr, plate_config_path=args.ocr_config)
    else:
        ocr = LicensePlateRecognizer(args.ocr)
    paths = load_split(args.data, args.split, args.limit)
    result = evaluate(paths, detector, ocr, args.scale)
    print(json.dumps({"split": args.split, "scale": args.scale, "detector": args.detector,
                      "ocr": args.ocr, **result}))


if __name__ == "__main__":
    main()
