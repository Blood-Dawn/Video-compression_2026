"""
background_subtraction.py

Wraps OpenCV background subtraction algorithms for static surveillance cameras.
All algorithms are CPU-only and designed to run on legacy hardware.

Supported methods:
  - MOG2  (Mixture of Gaussians v2) -- best general-purpose choice
  - KNN   (K-Nearest Neighbors)     -- better for scenes with sudden illumination changes
  - GMG   (Godbehere-Matsukawa-Goldberg) -- slower but very clean masks

Night mode:
  Pass night_mode=True to enable two improvements for low-light footage:
    1. CLAHE preprocessing: normalizes local contrast before background subtraction,
       which significantly reduces bloom/halo effects from point light sources
       (streetlamps, vehicle headlights). Frames are converted to LAB colorspace,
       CLAHE is applied to the L (luminance) channel only, then converted back to BGR.
    2. Higher var_threshold: at night, sensor noise and light flicker raise the
       baseline pixel variance, so night mode uses VAR_THRESHOLD_NIGHT instead of
       VAR_THRESHOLD_DAY to cut false positives from static noise without missing
       real objects.

Usage:
    # Daytime (default):
    from background_subtraction import BackgroundSubtractor
    bs = BackgroundSubtractor(method="MOG2")
    mask = bs.apply(frame)

    # Night mode:
    bs = BackgroundSubtractor(method="MOG2", night_mode=True)
    mask = bs.apply(frame)

    # Manual CLAHE only (no threshold change):
    bs = BackgroundSubtractor(method="MOG2", use_clahe=True)

Author: Bloodawn (KheivenD)
"""

import cv2
import numpy as np
from dataclasses import dataclass

from surveillance.engine.motion.camera_shake import CameraShake


@dataclass
class ForegroundRegion:
    """Bounding box of a detected foreground object.

    ``area`` is the contour area, except after expand(), where it is the padded box area.
    """
    x: int
    y: int
    w: int
    h: int
    area: int

    def to_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.w, self.h)

    def expand(self, pad: int, frame_w: int, frame_h: int) -> "ForegroundRegion":
        """Expand bounding box by pad pixels, clamped to frame bounds."""
        x = max(0, self.x - pad)
        y = max(0, self.y - pad)
        x2 = min(frame_w, self.x + self.w + pad)
        y2 = min(frame_h, self.y + self.h + pad)
        return ForegroundRegion(x, y, x2 - x, y2 - y, (x2 - x) * (y2 - y))


# MOG2 is the largest single cost of motion detection, so frames at least this
# wide are halved first, which more than halves that cost. Averaging four pixels
# also lowers the noise, so the threshold comes down with it: on labelled and
# hand checked footage this keeps as much of each moving object as full size did.
_HALF_FROM_WIDTH = 1280
_HALF_THRESHOLD = 0.7
# Brightness levels of slack around the neighbouring background pixels.
_EDGE_GIVE = 10
# A blob is real motion when at least this share of it matches no neighbour.
_NEW_SHARE = 0.05


class BackgroundSubtractor:
    """
    Wraps OpenCV background subtraction for surveillance use.
    Designed for static cameras with slow-moving or infrequent targets.

    Supports a night_mode flag that enables CLAHE preprocessing and a higher
    var_threshold to compensate for the increased pixel noise and light glare
    present in low-light footage.
    """

    SUPPORTED_METHODS = ("MOG2", "KNN", "GMG")

    # Default var_threshold values tuned per lighting condition.
    # MOG2's varThreshold is a threshold on the squared Mahalanobis distance from
    # the background model (16 is about 4 sigma, 50 about 7).
    # At night, ambient noise raises this baseline, so we need a higher threshold
    # to avoid flagging sensor grain and light flicker as foreground objects.
    VAR_THRESHOLD_DAY = 50    # OpenCV's own default is 16
    VAR_THRESHOLD_NIGHT = 60  # higher still for night sensor grain and light flicker

    def __init__(
        self,
        method: str = "MOG2",
        history: int = 500,
        min_area: int = 500,
        learning_rate: float = -1,
        morph_kernel_size: int = 5,
        night_mode: bool = False,
        use_clahe: bool = False,
        clahe_clip_limit: float = 2.0,
        clahe_tile_size: int = 8,
        var_threshold: int | None = None,
        steady_camera: bool = True,
        relearn_frames: int = 30,
    ):
        """
        Args:
            method: One of MOG2, KNN, GMG.
            history: Number of frames used to build the background model.
                     Higher = more stable but slower to adapt to scene changes.
            min_area: Minimum contour area in pixels to count as a foreground object.
                      Filters out small noise blobs. 500px is good for 320x240 footage;
                      increase to 1500-2000 for HD footage.
            learning_rate: Background model update rate. -1 = automatic (recommended).
                           0 = never update (frozen background), 1 = replace every frame.
            morph_kernel_size: Size of the elliptical structuring element used for
                               morphological cleanup (opening and closing) of the mask.
                               Larger = smoother masks but may merge nearby objects.
            night_mode: If True, enables both CLAHE preprocessing and the higher
                        night-tuned var_threshold. This is the recommended way to
                        run the detector on low-light footage. Equivalent to setting
                        use_clahe=True and var_threshold=VAR_THRESHOLD_NIGHT.
            use_clahe: If True, applies CLAHE (Contrast Limited Adaptive Histogram
                       Equalization) to each frame before background subtraction.
                       Works in LAB colorspace so only luminance is equalized, leaving
                       color channels intact. Reduces halo/bloom from point light sources.
                       Can be used independently of night_mode.
            clahe_clip_limit: CLAHE contrast limit parameter. Higher = more aggressive
                              contrast enhancement. Default 2.0 is conservative and safe.
                              Values above 4.0 can introduce artifacts.
            clahe_tile_size: CLAHE tile grid size (applied as tile x tile grid).
                             Smaller tiles = more localized equalization, better for
                             scenes with extreme local contrast like streetlamps.
                             Default 8 means an 8x8 grid of tiles.
            var_threshold: Override the MOG2 varThreshold directly. If None, uses
                           VAR_THRESHOLD_NIGHT when night_mode=True, else VAR_THRESHOLD_DAY.
                           Only applies to MOG2 (KNN uses a different internal parameter).
            steady_camera: Line frames up before subtraction when the camera
                           wobbles, and report the whole frame as foreground
                           while it is being panned or has just been moved.
                           A camera that holds still is not affected.
            relearn_frames: After a camera move, how many frames count as all
                            foreground while the model learns the new view.
        """
        if method not in self.SUPPORTED_METHODS:
            raise ValueError(f"method must be one of {self.SUPPORTED_METHODS}")

        self.method = method
        self.min_area = min_area
        self.learning_rate = learning_rate
        self.night_mode = night_mode

        # CLAHE is enabled either by night_mode or the explicit use_clahe flag
        self.use_clahe = use_clahe or night_mode
        if self.use_clahe:
            self._clahe = cv2.createCLAHE(
                clipLimit=clahe_clip_limit,
                tileGridSize=(clahe_tile_size, clahe_tile_size),
            )
        else:
            self._clahe = None

        # Resolve var_threshold: explicit arg > night_mode default > day default
        if var_threshold is not None:
            resolved_threshold = var_threshold
        elif night_mode:
            resolved_threshold = self.VAR_THRESHOLD_NIGHT
        else:
            resolved_threshold = self.VAR_THRESHOLD_DAY

        self._kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE, (morph_kernel_size, morph_kernel_size)
        )

        self._history = history
        self._var_threshold = resolved_threshold
        self.relearn_frames = max(1, int(relearn_frames))
        self._relearning = 0
        self._shake = CameraShake() if steady_camera else None
        self._bg_range = None     # (low, high) background, one pixel of give
        self._bg_age = 0
        # The frame and mask lined up with the background model. Same objects as
        # the inputs until the camera is found to wobble.
        self.aligned_frame = None
        self.aligned_mask = None
        self._frame_size = (0, 0)
        # True while the view is new: the caller keeps the whole frame.
        self.camera_moving = False
        self._build_model(method)

    def _build_model(self, method: str) -> None:
        history = self._history
        if method == "MOG2":
            self._subtractor = cv2.createBackgroundSubtractorMOG2(
                history=history, varThreshold=self._var_threshold, detectShadows=False
            )
        elif method == "KNN":
            self._subtractor = cv2.createBackgroundSubtractorKNN(
                history=history, detectShadows=True
            )
        elif method == "GMG":
            # GMG requires opencv-contrib-python (cv2.bgsegm module), which is
            # what pyproject.toml installs. An environment built some other way
            # (plain opencv-python, or easyocr's headless build clobbering it)
            # lacks bgsegm, so raise a clear error rather than an
            # AttributeError at apply() time.
            if not hasattr(cv2, "bgsegm"):
                raise ImportError(
                    "GMG requires 'opencv-contrib-python'. "
                    "Install it with: pip install opencv-contrib-python "
                    "(remove opencv-python first to avoid conflicts)."
                )
            self._subtractor = cv2.bgsegm.createBackgroundSubtractorGMG(
                initializationFrames=history
            )

    def _apply_clahe(self, frame: np.ndarray) -> np.ndarray:
        """
        Applies CLAHE to the luminance channel of a BGR frame.

        Converts to LAB colorspace so we equalize only brightness (L channel),
        not hue or saturation. This preserves color information for downstream
        processing while normalizing the contrast caused by point light sources.

        Without CLAHE, a streetlamp at night creates a bright halo around it that
        the background model may flag as foreground because the brightness varies
        slightly from frame to frame. After CLAHE, that halo is suppressed and
        the surrounding pixels become more uniform, reducing false positives.

        Args:
            frame: BGR image as uint8 numpy array.

        Returns:
            CLAHE-equalized BGR image, same shape and dtype as input.
        """
        lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
        lab[:, :, 0] = self._clahe.apply(lab[:, :, 0])
        return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)

    def _model_input(self, frame: np.ndarray) -> np.ndarray:
        """What the background model sees: a large frame halved, CLAHE if asked."""
        height, width = frame.shape[:2]
        self._frame_size = (width, height)
        if self.method == "MOG2":
            half = width >= _HALF_FROM_WIDTH
            if half:
                frame = cv2.resize(frame, (width // 2, height // 2), interpolation=cv2.INTER_AREA)
            self._subtractor.setVarThreshold(
                self._var_threshold * (_HALF_THRESHOLD if half else 1.0))
        return self._apply_clahe(frame) if self.use_clahe else frame

    def apply(self, frame: np.ndarray) -> np.ndarray:
        """
        Apply background subtraction to a frame, with optional CLAHE preprocessing.

        If use_clahe or night_mode is enabled, CLAHE equalization is applied to
        the frame before it is passed to the background model. This improves mask
        quality significantly in low-light footage with point light sources.

        The CLAHE-processed frame is only used for background model input; the
        original unprocessed frame is what gets encoded by the compression module.

        Args:
            frame: BGR image as uint8 numpy array, any resolution.

        Returns:
            Binary mask as uint8 array with same spatial dimensions as frame.
            255 = foreground pixel, 0 = background pixel. The mask is in the
            frame's own coordinates, also when the frame was lined up first.
        """
        to_current = None
        if self._shake is not None:
            to_current = self._shake.update(frame)
            if self._shake.moved:
                self._build_model(self.method)
                self._bg_range = None
                self._relearning = self.relearn_frames
        self.camera_moving = self._relearning > 0
        if to_current is not None:
            frame = self._warp(frame, to_current, back=True)
        self.aligned_frame = frame
        model_input = self._model_input(frame)

        raw_mask = self._subtractor.apply(model_input, learningRate=self.learning_rate)

        # KNN marks shadows as 127; keep only hard foreground (255).
        _, binary = cv2.threshold(raw_mask, 200, 255, cv2.THRESH_BINARY)

        # Close fills small gaps inside objects, then open removes speckle noise.
        cleaned = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, self._kernel)
        mask = cv2.morphologyEx(cleaned, cv2.MORPH_OPEN, self._kernel)
        if to_current is not None:
            mask = self._drop_edge_blobs(model_input, mask)
        if mask.shape[:2] != frame.shape[:2]:
            mask = cv2.resize(mask, self._frame_size, interpolation=cv2.INTER_NEAREST)
        self.aligned_mask = mask
        if self.camera_moving:
            self._relearning -= 1
            return np.full(mask.shape, 255, np.uint8)
        if to_current is not None:
            mask = self._warp(mask, to_current, back=False)
        return mask

    @staticmethod
    def _warp(image: np.ndarray, to_current: np.ndarray, back: bool) -> np.ndarray:
        """Move a frame into reference coordinates (back) or a mask out of them."""
        h, w = image.shape[:2]
        flags = cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP if back else cv2.INTER_NEAREST
        border = cv2.BORDER_REPLICATE if back else cv2.BORDER_CONSTANT
        return cv2.warpAffine(image, to_current, (w, h), flags=flags, borderMode=border)

    def background_image(self) -> np.ndarray | None:
        """The model's picture of the empty scene at frame size, or None."""
        background = self._model_background()
        if background is None or background.shape[1::-1] == self._frame_size:
            return background
        return cv2.resize(background, self._frame_size, interpolation=cv2.INTER_LINEAR)

    def _model_background(self) -> np.ndarray | None:
        try:
            return self._subtractor.getBackgroundImage()
        except cv2.error:
            return None

    def _drop_edge_blobs(self, frame: np.ndarray, mask: np.ndarray) -> np.ndarray:
        """Drop blobs that are only the background seen one pixel to the side.

        Lining up is never exact (interpolation, rolling shutter, a swaying
        pole), and what is left shows up as thin lines along hard edges. A blob
        is dropped whole or kept whole, so a real object is never thinned.
        """
        self._bg_age -= 1
        if self._bg_range is None or self._bg_age < 0:
            background = self._model_background()
            if background is None or background.shape != frame.shape:
                return mask
            square = np.ones((3, 3), np.uint8)
            give = (_EDGE_GIVE,) * 4
            self._bg_range = (cv2.subtract(cv2.erode(background, square), give),
                              cv2.add(cv2.dilate(background, square), give))
            self._bg_age = 15
        low, high = self._bg_range
        outside = cv2.max(cv2.subtract(low, frame), cv2.subtract(frame, high))
        if outside.ndim == 3:
            outside = cv2.max(cv2.max(outside[:, :, 0], outside[:, :, 1]), outside[:, :, 2])
        count, labels = cv2.connectedComponents(mask)
        if count <= 1:
            return mask
        inside_blob = mask > 0
        ids = labels[inside_blob]
        total = np.bincount(ids, minlength=count)
        new = np.bincount(ids, weights=outside[inside_blob] > 0, minlength=count)
        keep = new >= _NEW_SHARE * total
        keep[0] = False
        return np.where(keep[labels], 255, 0).astype(np.uint8)

    def get_foreground_regions(
        self,
        mask: np.ndarray,
        pad: int = 20,
    ) -> list[ForegroundRegion]:
        """
        Find bounding boxes of foreground objects in the mask.

        Args:
            mask: Binary mask from apply().
            pad: Extra pixels to pad around each bounding box. Padding ensures
                 the full object is included even if the mask is slightly undersized.

        Returns:
            List of ForegroundRegion objects sorted by area descending.
        """
        contours, _ = cv2.findContours(
            mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )

        h, w = mask.shape[:2]
        regions = []
        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < self.min_area:
                continue
            x, y, bw, bh = cv2.boundingRect(cnt)
            region = ForegroundRegion(x, y, bw, bh, int(area))
            regions.append(region.expand(pad, w, h))

        return sorted(regions, key=lambda r: r.area, reverse=True)

    def draw_regions(
        self,
        frame: np.ndarray,
        regions: list[ForegroundRegion],
        color: tuple[int, int, int] = (0, 255, 0),
        thickness: int = 2,
    ) -> np.ndarray:
        """Draw bounding boxes on a copy of the frame for visualization."""
        vis = frame.copy()
        for r in regions:
            cv2.rectangle(vis, (r.x, r.y), (r.x + r.w, r.y + r.h), color, thickness)
        return vis
