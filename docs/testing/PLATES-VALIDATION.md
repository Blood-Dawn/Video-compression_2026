# Plate reader: in-process ONNX coexistence - empirical validation (R4 Phase 5)

Date: 2026-07-04. The deep research (docs/research/RESEARCH-PLATES.md) could not confirm
from package metadata alone that a `--no-deps` install of the ankandrew ONNX
ALPR stack actually RUNS against SVCS's `opencv-contrib-python` without pulling
`opencv-python-headless`. This was tested locally in a THROWAWAY venv (never the
core/dev env). Result: **YES, it works in one environment.**

## Exact commands (throwaway venv, mirroring SVCS core deps)
```
python -m venv plates_val
plates_val/Scripts/python -m pip install "opencv-contrib-python>=4.8.0,<4.11.0" "numpy<2.0.0" \
    "onnxruntime>=1.16.0" tqdm "pyyaml>=6.0"       # <- all already in SVCS core
plates_val/Scripts/python -m pip install --no-deps fast-plate-ocr open-image-models
plates_val/Scripts/python -m pip install rich      # <- the ONLY missing runtime dep
```

## Verified results
- `pip list` shows `opencv-contrib-python 4.10.0.84` as the ONLY opencv variant;
  `opencv-python-headless` was NOT pulled. No torch anywhere.
- `import cv2` -> 4.10.0 with `cv2.bgsegm` PRESENT (MOG2 intact, NOT clobbered).
- `import fast_plate_ocr` and `import open_image_models` both succeed against
  contrib cv2 + onnxruntime + numpy.
- `LicensePlateRecognizer('cct-xs-v1-global-model')` instantiates (downloads a
  small ONNX model from the HF hub on first use).
- Real inference: `rec.run(bgr_crop)` -> `[PlatePrediction(plate='33366', ...)]`.
- The `open-image-models 0.5.1 requires opencv-python-headless, which is not
  installed` line is a pip RESOLVER warning only - import and inference both
  succeed, because the runtime does a plain `import cv2` that contrib satisfies.

## Package APIs captured (for the backend adapter)
- OCR: `from fast_plate_ocr import LicensePlateRecognizer`;
  `LicensePlateRecognizer(model).run(bgr_img) -> list[PlatePrediction]`;
  `PlatePrediction` has `.plate` (str) and `.char_probs` (per-char list or None;
  None for the xs model).
- Detection (optional): `from open_image_models import LicensePlateDetector`;
  `LicensePlateDetector(model).predict(frame) -> list` of detections
  (bounding box + confidence); empty on a blank frame.

## Minimal dependency delta for SVCS
Beyond the existing core (numpy, pyyaml, tqdm, onnxruntime, opencv-contrib):
- add `rich` (the only missing runtime dep), and install `fast-plate-ocr` +
  `open-image-models` with `--no-deps` so `opencv-python-headless` is never
  pulled.
- ALSO ensure `onnxruntime>=1.19.2`: the plate DETECTOR (open-image-models)
  pins that floor, which is HIGHER than core's `>=1.16.0`. Because the install
  is `--no-deps`, this floor is not resolver-enforced. On an env resolved to
  onnxruntime in [1.16, 1.19.2) the OCR loads but the detector silently fails
  to load (OCR-only mode, no plate detection). `scripts/dev/install_plates.ps1`
  installs `onnxruntime>=1.19.2` and its `-Verify` reports the detector state;
  `PlateReader.status()` exposes `plate_detector` so the GUI can show it. This
  skew was NOT exercised in the run below (the venv installed a fresh
  onnxruntime, which pulled a current >=1.19.2 wheel).

## Conclusion
The in-process ONNX plate reader is viable in ONE environment/exe. SVCS ships it
via a documented `--no-deps` recipe (a resolver `extra` cannot express
`--no-deps`, and would pull headless). The new `_FastPlateOcrBackend` is
auto-selected when present and degrades gracefully when absent.

## Maintenance liability (carried to BLOCKERS)
`--no-deps` means the cv2/numpy expectations of these packages are not enforced
by the resolver - re-audit on every fast-plate-ocr / open-image-models upgrade.
Model weights download from the HF hub on first use (or bundle them in the
installer - verify the individual model's license before bundling).

## Accuracy on RodoSol-ALPR (2026-12-26)
`scripts/dev/eval_plates.py` scores the detector and reader on a local copy of
RodoSol-ALPR (Laroca et al., VISAPP 2022: toll cameras in Brazil, academic and
non commercial use, so no image from it is in this repository). "Read" means every character right, over 800 validation pictures,
a quarter each of cars and motorcycles with Brazilian and Mercosur plates.

| Detector and reader | Plates found | Plates read |
|---|---|---|
| tiny 384 detector, xs v1 reader (before) | 80% | 61% |
| tiny 384 detector, s v2 reader | 80% | 68% |
| small 608 detector, s v2 reader (now) | 97% | 79% |

On the 8,000 picture testing split, whose plates do not appear in the
training or validation splits, the reader before read 63% and the reader now
reads 83% (plates found: 81% before, 97% now).

The bigger detector mostly helps the small two line motorcycle plates (found
47% and 75% before, 91% and 97% now). It takes longer per frame. These are
Brazilian plates from fixed close cameras, so the numbers do not tell how well
US street footage reads.

The reader also now hands the model RGB pictures. It passed OpenCV's BGR
before, which cost about a point and a half.

A model trained on your own data can be tried without adding it to the
repository or the installer: set `SVCS_PLATE_OCR_MODEL` to its `.onnx` file and
`SVCS_PLATE_OCR_CONFIG` to its plate config.

## The Brazilian model and United States plates (2026-12-30)

`models/rodosol/` holds the reader further trained on RodoSol-ALPR (credit and
terms in its NOTICE.md). On the RodoSol testing split it read 94.49% of plates
against 82.59% for the general reader. `scripts/dev/eval_plates_us.py` compares
the two on the 222 United States pictures of
[openalpr/benchmarks](https://github.com/openalpr/benchmarks), same detector:

| Picture size | Plates found | General reads | Brazilian reads |
|---|---|---|---|
| full | 100% | 86.9% | 74.8% |
| half | 100% | 72.1% | 56.3% |
| 0.35 | 100% | 39.2% | 26.6% |

So the general reader stays the default and the Brazilian one is a choice in
Tools.
