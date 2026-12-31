"""
Compare the two plate reader models on United States plates.

    git clone https://github.com/openalpr/benchmarks
    python scripts/dev/eval_plates_us.py --data benchmarks/endtoend/us

Each .txt there holds: picture name, x, y, width, height, plate text.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import cv2
from fast_plate_ocr import LicensePlateRecognizer
from open_image_models import LicensePlateDetector

from eval_plates import iou, read_text

_RODOSOL = Path(__file__).resolve().parents[2] / "models" / "rodosol"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--scale", type=float, default=1.0)
    args = parser.parse_args()

    detector = LicensePlateDetector("yolo-v9-s-608-license-plate-end2end", conf_thresh=0.25)
    readers = {
        "general": LicensePlateRecognizer("cct-s-v2-global-model"),
        "rodosol": LicensePlateRecognizer(
            onnx_model_path=_RODOSOL / "rodosol_s_v2.onnx",
            plate_config_path=_RODOSOL / "rodosol_s_v2_plate_config.yaml"),
    }
    totals: Counter = Counter()
    for note in sorted(args.data.glob("*.txt")):
        name, x, y, width, height, truth = note.read_text().split()[:6]
        image = cv2.imread(str(note.parent / name))
        if args.scale != 1.0:
            image = cv2.resize(image, None, fx=args.scale, fy=args.scale,
                               interpolation=cv2.INTER_AREA)
        x, y, width, height = (int(int(v) * args.scale) for v in (x, y, width, height))
        totals["n"] += 1
        for found in detector.predict(image) or []:
            box = found.bounding_box
            if iou((box.x1, box.y1, box.x2, box.y2), (x, y, x + width, y + height)) >= 0.4:
                crop = image[max(0, box.y1):box.y2, max(0, box.x1):box.x2]
                totals["found"] += 1
                for key, reader in readers.items():
                    totals[key] += read_text(reader, crop) == truth.upper()
                break
    print(json.dumps({"scale": args.scale, **totals}))


if __name__ == "__main__":
    main()
