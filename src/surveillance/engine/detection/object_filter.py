"""
object_filter.py

YOLO-based classification gate for the surveillance pipeline.

Problem it solves:
    MOG2/KNN background subtraction detects ANY pixel change. Leaves blowing
    in wind, shadows shifting, light flickering as foreground regions. On
    videos with dynamic backgrounds (trees, flags, water) this produces
    thousands of false ROIs, making mode1/2/3 behave exactly like mode0
    (every frame has "detections").

Solution:
    After MOG2 produces bounding boxes, run each box crop through YOLOv8-nano.
    Only pass boxes through to the encoder if YOLO confirms a target class
    (person, vehicle, animal, etc.). Everything else (leaves, branches,
    shadows get discarded.

Architecture:
    - Uses YOLOv8-nano (yolov8n.pt, ~6 MB) (fast enough to run on CPU at
      real-time on small crops. On CUDA it's essentially free.
    - Crops each MOG2 bounding box from the frame and classifies it.
    - Boxes below a minimum size are skipped (YOLO gains nothing on tiny chips).
    - Results are cached per frame so multiple calls don't re-run inference.
    - Falls back transparently if ultralytics is not installed. All boxes pass.

Static suppression mask (optional):
    Regions that have ONLY ever produced false detections can be added to a
    suppression mask. Boxes there skip YOLO, except on every
    suppress_recheck_every-th frame, when they are classified again; a target
    found there clears the cell, so a person walking into a former leaf area
    is still detected.

Usage in pipeline.py:
    from surveillance.engine.detection.object_filter import ObjectFilter

    obj_filter = ObjectFilter(confidence=0.35, device="cuda")

    # In per-frame loop:
    regions = subtractor.get_foreground_regions(mask)
    regions = obj_filter.filter(frame, regions)   # drop leaves/shadows

Author: Bloodawn / KheivenD
"""

from __future__ import annotations

import logging
import math

import cv2
import numpy as np

from surveillance.engine import gpu_use

log = logging.getLogger(__name__)

_VEHICLE_CLASSES = {"bicycle", "car", "motorcycle", "bus", "truck", "train", "boat", "airplane"}
_PERSON_CLASSES  = {"person"}
_ANIMAL_CLASSES  = {"bird", "cat", "dog", "horse", "sheep", "cow",
                    "elephant", "bear", "zebra", "giraffe"}
_CARRIED_CLASSES = {"backpack", "handbag", "suitcase"}

# The only classes that are written to a clip's metadata (and so reach Search).
# The detector knows all 80 COCO classes, and at the 0.30 confidence threshold
# it sometimes calls a person's shadow a "cow" or a bag a "chair". Those hits
# may still help decide what to keep, but they are not worth finding later.
STORED_CLASSES = frozenset({
    "person", "car", "truck", "bus", "motorcycle", "bicycle", "dog", "cat",
})


def storable(classes) -> set:
    """The subset of ``classes`` that should be stored with the clip."""
    return {c for c in classes if c in STORED_CLASSES}


def _label_from_classes(classes: set) -> str:
    """Map a set of COCO class names to a human-readable segment type label."""
    has_vehicle = bool(classes & _VEHICLE_CLASSES)
    has_person  = bool(classes & (_PERSON_CLASSES | _CARRIED_CLASSES))
    has_animal  = bool(classes & _ANIMAL_CLASSES)

    if has_vehicle and has_person:
        return "person+vehicle"
    if has_vehicle and has_animal:
        return "vehicle+animal"
    if has_person and has_animal:
        return "person+animal"
    if has_vehicle:
        return "vehicle"
    if has_person:
        return "person"
    if has_animal:
        return "animal"
    if classes:
        return "other"
    return "unknown"


# HSV hue ranges for dominant-color labelling.
# Hue is 0-179 in OpenCV (half of 360°).
_HUE_RANGES = [
    ("red",    [(0, 10), (160, 179)]),   # wraps around
    ("orange", [(10, 22)]),
    ("yellow", [(22, 38)]),
    ("green",  [(38, 82)]),
    ("cyan",   [(82, 100)]),
    ("blue",   [(100, 130)]),
    ("purple", [(130, 160)]),
]


def detect_dominant_color(frame: np.ndarray, x: int, y: int, w: int, h: int) -> str:
    """Return the dominant color label for the center 50% of a bounding box.

    Uses Cody Hayashi's approach: crop the central region of the box to reduce
    road/background contamination, build an HSV histogram, and map the peak
    hue bin to a color name.

    Returns one of: red, orange, yellow, green, cyan, blue, purple,
                    white, black, gray, or unknown.
    """
    fh, fw = frame.shape[:2]

    # Center 50% crop
    cx, cy = x + w // 2, y + h // 2
    cw, ch = max(4, w // 2), max(4, h // 2)
    x1 = max(0, cx - cw // 2); y1 = max(0, cy - ch // 2)
    x2 = min(fw, cx + cw // 2); y2 = min(fh, cy + ch // 2)
    if x2 <= x1 or y2 <= y1:
        return "unknown"

    hsv = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2HSV)
    h_ch, s_ch, v_ch = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]

    # Achromatic check: pixels with low saturation or extreme brightness
    total = h_ch.size
    low_sat = s_ch < 50
    white_px = np.count_nonzero((s_ch < 40) & (v_ch > 200))
    black_px = np.count_nonzero(v_ch < 50)
    gray_px = np.count_nonzero(low_sat & (v_ch >= 50) & (v_ch <= 200))

    achromatic = white_px + black_px + gray_px
    if achromatic > total * 0.55:
        if white_px >= black_px and white_px >= gray_px:
            return "white"
        if black_px >= gray_px:
            return "black"
        return "gray"

    # Only saturated pixels carry a meaningful hue.
    hues = h_ch[~low_sat]
    if hues.size == 0:
        return "gray"

    # 8-bit HSV hue is an integer in 0..179, so a bincount is the 180-bin
    # histogram without np.histogram's float binning overhead.
    hist = np.bincount(hues, minlength=180)

    best_label, best_score = "unknown", 0
    for label, ranges in _HUE_RANGES:
        score = sum(int(hist[lo:hi].sum()) for lo, hi in ranges)
        if score > best_score:
            best_score = score
            best_label = label

    return best_label


def _direction_sectors(motion_vectors) -> tuple[list[int], int]:
    """Bin movement directions into 8 sectors (E, SE, S, SW, W, NW, N, NE).

    Returns (counts per sector, number of moving vectors). Near-stationary
    blobs (magnitude 1 px or less) are ignored.
    """
    sectors = [0] * 8
    n = 0
    for dx, dy in motion_vectors:
        if math.hypot(dx, dy) > 1.0:
            angle = math.degrees(math.atan2(dy, dx)) % 360
            sectors[int(angle // 45) % 8] += 1
            n += 1
    return sectors, n


def detect_scene_type(motion_vectors: list[tuple[float, float]], roi_count: int,
                      frame_w: int = 0, frame_h: int = 0) -> str:
    """Heuristic scene-type classifier based on motion direction diversity.

    Args:
        motion_vectors: List of (dx, dy) displacement vectors for detected
                        ROIs across recent frames, already compensated for
                        this frame's own camera motion by the caller (see
                        run_pipeline()'s per-frame accumulation) - a plain
                        camera pan should no longer look like multi-object
                        traffic here.
        roi_count:      Total ROI count for the segment.
        frame_w:        Frame width in pixels (0 if unknown).
        frame_h:        Frame height in pixels (0 if unknown).

    Returns one of: highway | intersection | parking | street | handheld |
    unknown

    A portrait/vertical frame (frame_h > frame_w) short-circuits straight to
    "handheld": the fixed-camera-traffic labels below (highway,
    intersection, parking) assume a stationary, wide-angle surveillance
    camera, an assumption a vertical phone-shot clip never meets. Without
    this check, panning/shaky handheld footage with 2-3 people or vehicles
    in frame could scatter across motion-direction sectors from camera
    movement alone and read as "intersection" even with zero real
    cross-traffic - which is exactly the bug this fixes.
    """
    if frame_h > 0 and frame_w > 0 and frame_h > frame_w:
        return "handheld"

    if not motion_vectors or roi_count < 3:
        return "unknown"

    sectors, n_angles = _direction_sectors(motion_vectors)
    if n_angles < 3:
        return "unknown"

    active_sectors = sum(1 for s in sectors if s > 0)
    dominant_share = max(sectors) / n_angles

    if dominant_share > 0.70:
        # Most motion goes one way → highway / one-way street
        return "highway"
    if active_sectors >= 3 and dominant_share < 0.55:
        # Traffic crossing in multiple directions → intersection
        return "intersection"
    if dominant_share < 0.45 and roi_count < 20:
        # Scattered slow movement → parking lot
        return "parking"

    return "street"


# COCO classes that are considered "real targets" worth recording.
# Everything outside this set (potted plant, kite, sports ball, etc.) is
# treated as a false detection and discarded.
DEFAULT_TARGET_CLASSES = frozenset(
    _VEHICLE_CLASSES | _PERSON_CLASSES | _ANIMAL_CLASSES | _CARRIED_CLASSES
)

# Minimum bbox dimension (px) to bother running YOLO on.
# Boxes smaller than this are too small for meaningful classification.
# pass them through unfiltered so tiny but real targets aren't silently lost.
_MIN_CLASSIFY_PX = 20

# Smallest crop, in pixels, when a box is judged with its surroundings.
_MIN_CONTEXT_PX = 96

# Minimum confidence for a YOLO detection to count as confirmed.
_DEFAULT_CONFIDENCE = 0.30


class ObjectFilter:
    """
    Classification gate: runs YOLOv8-nano on MOG2 bounding boxes and drops
    boxes that don't contain a target-class object.

    Falls back to pass-through (all boxes kept) if ultralytics is not installed
    or the model can't be loaded. The pipeline continues working without
    the leaf/shadow filtering.

    Args:
        confidence:      Minimum YOLO confidence to accept a detection (0-1).
        device:          "cuda", "cpu", or "auto" (auto-detects CUDA).
        target_classes:  Set of COCO class names to keep. Defaults to
                         DEFAULT_TARGET_CLASSES.
        min_box_px:      Minimum bbox side length (px) to run YOLO on.
                         Smaller boxes pass through unfiltered.
        use_suppression: If True, build a static suppression mask for regions
                         that have only ever produced false detections.
        suppress_after:  Number of consecutive false-only frames in a grid cell
                         before it gets suppressed.
    """

    def __init__(
        self,
        confidence: float = _DEFAULT_CONFIDENCE,
        device: str = "auto",
        target_classes: set | None = None,
        min_box_px: int = _MIN_CLASSIFY_PX,
        use_suppression: bool = True,
        suppress_after: int = 30,
        backend: str = "auto",
        use_pose: bool = False,
        pose_confidence: float = _DEFAULT_CONFIDENCE,
        pose_min_keypoints: int = 4,
        context_pad: float = 0.0,
    ) -> None:
        self.confidence = confidence
        # 0 classifies the bare box. Above 0, a square with this much margin
        # on each side is classified, and only objects centred inside the box
        # count. The model misses many small objects cut tight to their edges.
        self.context_pad = context_pad
        self.target_classes = target_classes if target_classes is not None else DEFAULT_TARGET_CLASSES
        self.min_box_px = min_box_px
        self.use_suppression = use_suppression
        self.suppress_after = suppress_after
        # Speed: a moving object barely changes between frames, so a box that
        # overlaps one YOLO already classified in the last few frames reuses
        # that answer instead of running the model again. Measured 2026-11-25:
        # YOLO on every box of every frame took modes 1-3 from ~1.9x down to
        # ~1.0x playback speed on a 1080p clip.
        self.reclassify_every = 5
        self._label_cache: list = []      # [(x, y, w, h, labels|None, pose, frame_no)]
        self._frame_no = 0
        # Pose confirmation (planner 6.11): an additive, independent signal
        # on top of the existing bbox classifier - see pose_onnx_backend.py's
        # module docstring for why. Off by default; enabling it never
        # changes which boxes are kept, only whether a kept "person" box is
        # also flagged pose-verified.
        self.use_pose = bool(use_pose)
        self.pose_confidence = pose_confidence
        self.pose_min_keypoints = pose_min_keypoints
        # Inference backend selector (M2 TASK 2.1/2.2):
        #   "auto"  - DEFAULT (TASK 2.2): ONNX Runtime if its model+runtime are
        #             available, else PyTorch. The slim install has no torch, so
        #             this resolves to ONNX; a torch-only env resolves to torch.
        #   "onnx"  - force ONNX Runtime (slim install path).
        #   "torch" - force ultralytics/PyTorch.
        # The detector interface is backend-agnostic, so a future RT-DETR /
        # permissive detector slots in here without touching the pipeline.
        self.backend = str(backend or "torch").lower()

        # ONNX Runtime picks its own provider and the installed app has no torch,
        # so "auto" reaches it unchanged.
        self._onnx_device = device
        if device == "auto":
            try:
                import torch
                self._device = "cuda" if torch.cuda.is_available() else "cpu"
            except ImportError:
                self._device = "cpu"
        else:
            self._device = device

        self._model = None        # ultralytics YOLO (torch backend)
        self._onnx = None         # YoloOnnxDetector (onnx backend)
        self._backend = "none"    # which backend actually loaded
        self._available = False
        self._load_model()

        self._pose = None          # YoloPoseOnnxDetector (pose confirmation)
        self._pose_available = False
        if self.use_pose:
            self._load_pose()

        # Suppression state, built lazily on the first frame. The grid counts
        # false-only frames per cell; _suppressed_cells is the snapshot of
        # "count >= suppress_after" taken at the end of each filter() call,
        # so boxes within one frame are judged against the previous frame.
        self._suppress_grid: np.ndarray | None = None  # (rows, cols) int16
        self._suppressed_cells: np.ndarray | None = None  # (rows, cols) bool
        self._grid_cell = 32   # px per grid cell
        self._frame_shape: tuple[int, int] | None = None
        # A suppressed cell is still checked this often (frames), so a person
        # who walks into a former false-alarm area is found and the cell is
        # cleared, instead of the cell staying blind for the rest of the run.
        self.suppress_recheck_every = 10
        # True once the classifier has raised; boxes then pass through.
        self.detector_failing = False


    def _load_model(self) -> None:
        # Try ONNX first when requested ("onnx" or "auto"). It falls through to
        # the torch backend if the runtime or the exported .onnx is missing.
        if self.backend in ("onnx", "auto") and self._load_onnx():
            return
        if self.backend == "onnx":
            # Explicit onnx request that couldn't load: stay in pass-through
            # rather than silently switching to torch (which TASK 2.2 removes).
            log.warning("ObjectFilter: ONNX backend requested but unavailable "
                        "(pass-through mode).")
            return
        self._load_torch()

    def _load_onnx(self) -> bool:
        try:
            from surveillance.engine.detection.onnx_backend import YoloOnnxDetector
        except ImportError:
            return False
        from surveillance.engine.detection.onnx_backend import get_detector_size
        det = YoloOnnxDetector(confidence=self.confidence, device=self._onnx_device,
                               imgsz=get_detector_size() or 640)
        if not det.available:
            return False
        self._onnx = det
        self._backend = "onnx"
        self._available = True
        log.info("ObjectFilter: YOLOv8-nano (ONNX Runtime) loaded")
        return True

    def _load_torch(self) -> None:
        try:
            from ultralytics import YOLO  # type: ignore
        except ImportError:
            log.warning(
                "ultralytics not installed. ObjectFilter disabled (all boxes pass). "
                "To enable: pip install ultralytics"
            )
            return

        # A .pt file is a pickle, so it is only loaded from the app's own
        # folder, never from the working directory, and never downloaded
        # at run time.
        from surveillance.engine.detection.onnx_backend import _default_model_path
        weights = _default_model_path().with_suffix(".pt")
        if not weights.is_file():
            log.warning("ObjectFilter: %s not found (pass-through mode). "
                        "Place yolov8n.pt there to use the PyTorch backend.", weights)
            return
        try:
            self._model = YOLO(str(weights))
            if self._device == "cuda":
                self._model.to("cuda")
            self._backend = "torch"
            self._available = True
            log.info("ObjectFilter: YOLOv8-nano (PyTorch) loaded on %s", self._device.upper())
        except Exception as exc:
            log.warning("ObjectFilter: failed to load YOLOv8-nano (%s) (pass-through mode).", exc)

    def _load_pose(self) -> None:
        """Load the pose-confirmation detector (planner 6.11).

        Independent of which main backend loaded above: pose confirmation
        only ever runs on crops the main backend already classified as
        "person", so it is only useful alongside a working main backend,
        but its own availability is tracked separately and it always
        degrades gracefully (no pose model -> pose_confirmed always False,
        never an error, never a dropped detection).
        """
        try:
            from surveillance.engine.detection.pose_onnx_backend import YoloPoseOnnxDetector
        except ImportError:
            log.warning("ObjectFilter: pose_onnx_backend unavailable; "
                        "pose confirmation disabled.")
            return
        det = YoloPoseOnnxDetector(confidence=self.pose_confidence, device=self._onnx_device)
        if not det.available:
            log.warning("ObjectFilter: pose confirmation requested but the pose "
                        "ONNX model/runtime is unavailable (person boxes are still "
                        "kept; they just won't be flagged pose-verified).")
            return
        self._pose = det
        self._pose_available = True
        log.info("ObjectFilter: YOLOv8-nano-pose confirmation loaded")


    @property
    def active(self) -> bool:
        """True if YOLO is loaded and filtering is actually happening."""
        return self._available

    def _keep(self, kept: list, region, labels: set, pose_confirmed: bool) -> None:
        """Append ``region`` to ``kept`` and record its labels by its new index."""
        self.last_detected_classes[len(kept)] = labels
        self.last_pose_confirmed[len(kept)] = pose_confirmed
        kept.append(region)

    def _recheck_suppressed(self, frame, x, y, w, h):
        """(labels, pose_confirmed) for a suppressed box on a recheck frame
        when the model now finds a target, else None (still suppressed).

        Goes straight to the model: the label cache may still hold the false
        answer that suppressed this cell.
        """
        if self._frame_no % max(1, self.suppress_recheck_every):
            return None
        labels, pose_confirmed = self._classify_box_labels(frame, x, y, w, h)
        if labels is None:
            return None
        return labels, pose_confirmed

    def filter(self, frame: np.ndarray, regions: list) -> list:
        """Filter regions, keeping only confirmed target-class objects.

        After this call, ``self.last_detected_classes`` contains a dict mapping
        each kept region's index (in the returned list) to the set of COCO
        class names YOLO found inside it.  Use ``classify_detected_objects()``
        to turn that into a human-readable segment type label.
        """
        # Reset per-frame label tracking
        self._frame_no += 1
        self.last_detected_classes: dict[int, set[str]] = {}
        self.last_pose_confirmed: dict[int, bool] = {}

        if not self._available or not regions:
            # Pass-through: annotate every region as "unknown"
            for i in range(len(regions)):
                self.last_detected_classes[i] = set()
                self.last_pose_confirmed[i] = False
            return regions

        if self.use_suppression:
            self._init_suppression(frame.shape)

        kept        : list = []
        false_regions: list = []

        for region in regions:
            x, y, w, h = region.x, region.y, region.w, region.h

            if self.use_suppression and self._is_suppressed(x, y, w, h):
                rechecked = self._recheck_suppressed(frame, x, y, w, h)
                if rechecked is not None:
                    self._keep(kept, region, *rechecked)
                    self._reset_suppression(x, y, w, h)
                continue

            if w < self.min_box_px or h < self.min_box_px:
                # Too small to classify - pass through, label unknown
                self._keep(kept, region, set(), False)
                continue

            labels, pose_confirmed = self._cached_labels(frame, x, y, w, h)
            if labels is None:
                false_regions.append(region)
                continue
            self._keep(kept, region, labels, pose_confirmed)
            if self.use_suppression:
                self._reset_suppression(x, y, w, h)

        if self.use_suppression:
            for region in false_regions:
                self._increment_suppression(region.x, region.y, region.w, region.h)
            self._suppressed_cells = self._suppress_grid >= self.suppress_after

        return kept

    def classify_detected_objects(self) -> str:
        """Return a segment-level type label from the last filter() call.

        Combines all detected class names across every kept region and maps
        them to one of: person | vehicle | animal | person+vehicle |
        vehicle+animal | person+animal | other | unknown.
        """
        all_classes: set[str] = set()
        for labels in self.last_detected_classes.values():
            all_classes |= labels
        return _label_from_classes(all_classes)

    def pose_confirmed_count(self) -> int:
        """Count of regions from the last filter() call with a confirmed pose.

        0 whenever use_pose is False or the pose model/runtime is
        unavailable - this is purely additive metadata on top of
        classify_detected_objects(), never a substitute for it.
        """
        return sum(1 for v in self.last_pose_confirmed.values() if v)

    def reset_suppression(self) -> None:
        """Clear the suppression mask. Call when the source changes."""
        self._suppress_grid = None
        self._suppressed_cells = None
        self._frame_shape = None


    @staticmethod
    def _iou(a, b) -> float:
        ax, ay, aw, ah = a
        bx, by, bw, bh = b
        ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
        iy = max(0, min(ay + ah, by + bh) - max(ay, by))
        inter = ix * iy
        union = aw * ah + bw * bh - inter
        return inter / union if union > 0 else 0.0

    def _cached_labels(self, frame, x, y, w, h):
        """YOLO's answer for this box, reused from a recent overlapping box."""
        n = self._frame_no
        self._label_cache = [c for c in self._label_cache
                             if n - c[6] < self.reclassify_every]
        if self.reclassify_every > 1:
            for c in self._label_cache:
                if self._iou((x, y, w, h), c[:4]) >= 0.5:
                    return (set(c[4]) if c[4] is not None else None), c[5]
        labels, pose = self._classify_box_labels(frame, x, y, w, h)
        self._label_cache.append((x, y, w, h, labels, pose, n))
        return labels, pose

    def _classify_box_labels(
        self, frame: np.ndarray, x: int, y: int, w: int, h: int
    ) -> tuple[set | None, bool]:
        """Run YOLO on the bbox crop.

        Returns (found, pose_confirmed):
          found:          the set of target-class names found (may be empty
                          if only non-target classes appeared), or None if
                          no target was found at all and the box should be
                          discarded.
          pose_confirmed: True only when pose verification is enabled,
                          available, "person" is among the found classes,
                          and a coherent human skeleton (planner 6.11) was
                          found in the same crop. Always False otherwise -
                          this never widens what counts as a detection,
                          only narrows what counts as pose-verified.
        """
        fh, fw = frame.shape[:2]
        x1 = max(0, x); y1 = max(0, y)
        x2 = min(fw, x + w); y2 = min(fh, y + h)
        if x2 <= x1 or y2 <= y1:
            return None, False

        crop = frame[y1:y2, x1:x2]
        try:
            if self.context_pad > 0:
                found = self._classes_with_context(frame, x1, y1, x2, y2)
            else:
                found = self._classes_in_crop(crop)
        except Exception as exc:  # noqa: BLE001 - any backend error means "unknown"
            # Both backends land here on failure (the ONNX one raises
            # InferenceFailed), and the box is kept unlabelled: losing real
            # motion is worse than keeping a false alarm.
            if not self.detector_failing:
                log.warning("Object detector failing (%s); all motion boxes are "
                            "kept unfiltered until it recovers.", exc)
            self.detector_failing = True
            return set(), False

        if not found:
            return None, False  # None → discard box

        pose_confirmed = False
        if self._pose_available and "person" in found:
            try:
                pose_confirmed = self._pose.person_confirmed_in(
                    crop, conf=self.pose_confidence,
                    min_visible_keypoints=self.pose_min_keypoints,
                )
            except Exception as exc:
                log.debug("Pose classify error: %s", exc)
                pose_confirmed = False

        return found, pose_confirmed


    def classes_in_picture(self, picture) -> set:
        """Target classes anywhere in a whole picture; empty without a model."""
        return self._classes_in_crop(picture) if self.active else set()

    def _classes_in_crop(self, crop) -> set:
        """Target classes anywhere in the bare box."""
        if self._backend == "onnx":
            # ONNX backend returns the set of detected COCO class names.
            return {name for name in self._onnx.class_names_in(crop, conf=self.confidence)
                    if name in self.target_classes}
        results = self._model(crop, verbose=False, conf=self.confidence, device=self._device)
        if self._device == "cuda":
            gpu_use.note(gpu_use.DETECTION)
        return {result.names.get(int(box.cls[0]), "")
                for result in results for box in result.boxes} & set(self.target_classes)

    def _classes_with_context(self, frame, x1, y1, x2, y2) -> set:
        """Target classes centred in the box, seen in a padded square around it."""
        return {name for name, _ in self._detections_near(
            frame, x1, y1, x2, y2, self.context_pad)}

    def _detections_near(self, frame, x1, y1, x2, y2, pad) -> list:
        """(class, box) for each target centred in (x1, y1, x2, y2), looking at
        a square with ``pad`` margin around it. Boxes are in frame pixels."""
        fh, fw = frame.shape[:2]
        side = max(int(max(x2 - x1, y2 - y1) * (1 + 2 * pad)), _MIN_CONTEXT_PX)
        left = max(0, min((x1 + x2 - side) // 2, fw - side))
        top = max(0, min((y1 + y2 - side) // 2, fh - side))
        crop = frame[top:top + side, left:left + side]
        if self._backend == "onnx":
            seen = [(d.class_name, d.xyxy) for d in self._onnx.infer(crop)]
            # infer() reports a failed run with an empty list and this flag.
            if getattr(self._onnx, "last_infer_failed", False):
                raise RuntimeError("ONNX inference failed")
        else:
            seen = [(r.names.get(int(b.cls[0]), ""), [float(v) for v in b.xyxy[0]])
                    for r in self._model(crop, verbose=False, conf=self.confidence,
                                         device=self._device)
                    for b in r.boxes]
            if self._device == "cuda":
                gpu_use.note(gpu_use.DETECTION)
        return [(name, (int(left + bx1), int(top + by1), int(left + bx2), int(top + by2)))
                for name, (bx1, by1, bx2, by2) in seen
                if name in self.target_classes
                and x1 <= left + (bx1 + bx2) / 2 <= x2
                and y1 <= top + (by1 + by2) / 2 <= y2]

    def locate(self, frame, box) -> list:
        """Where the people and vehicles around ``box`` (x1, y1, x2, y2) are.

        Returns [(class name, (x1, y1, x2, y2))], or [] when there is no
        working detector. Used to keep hold of an object that has stopped.
        """
        if not self._available:
            return []
        x1, y1, x2, y2 = box
        try:
            seen = self._detections_near(frame, x1, y1, x2, y2,
                                         max(self.context_pad, 0.5))
        except Exception as exc:  # noqa: BLE001 - a failed look finds nothing
            log.debug("Object detector failed while locating: %s", exc)
            return []
        return [(name, b) for name, b in seen
                if name in _VEHICLE_CLASSES or name in _PERSON_CLASSES]

    def _init_suppression(self, shape: tuple) -> None:
        h, w = shape[:2]
        if self._frame_shape == (h, w):
            return
        self._frame_shape = (h, w)
        rows = (h + self._grid_cell - 1) // self._grid_cell
        cols = (w + self._grid_cell - 1) // self._grid_cell
        self._suppress_grid = np.zeros((rows, cols), dtype=np.int16)
        self._suppressed_cells = np.zeros((rows, cols), dtype=bool)
        log.debug("Suppression grid initialised: %dx%d cells", rows, cols)

    def _grid_window(self, x: int, y: int, w: int, h: int) -> np.ndarray:
        """View of the grid cells the bbox covers (empty for a degenerate box)."""
        c = self._grid_cell
        rows, cols = self._suppress_grid.shape
        r0, c0 = max(0, y // c), max(0, x // c)
        # Clamp the stop at the start: a negative stop would wrap around.
        r1 = max(r0, min(rows, (y + h - 1) // c + 1))
        c1 = max(c0, min(cols, (x + w - 1) // c + 1))
        return self._suppress_grid[r0:r1, c0:c1]

    def _is_suppressed(self, x: int, y: int, w: int, h: int) -> bool:
        if self._suppressed_cells is None:
            return False
        fh, fw = self._frame_shape
        cx = max(0, min(fw - 1, x + w // 2))
        cy = max(0, min(fh - 1, y + h // 2))
        return bool(self._suppressed_cells[cy // self._grid_cell, cx // self._grid_cell])

    def _increment_suppression(self, x: int, y: int, w: int, h: int) -> None:
        if self._suppress_grid is None:
            return
        cells = self._grid_window(x, y, w, h)
        cells[cells < 32767] += 1   # saturate instead of wrapping int16

    def _reset_suppression(self, x: int, y: int, w: int, h: int) -> None:
        if self._suppress_grid is None:
            return
        self._grid_window(x, y, w, h)[:] = 0
