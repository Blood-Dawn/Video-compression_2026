"""The still background and the sharpened regions that modes 2 and 3 encode.

One reason to change: how the background is built or refreshed.
"""

import logging
from collections import deque
import numpy as np

from surveillance.engine.motion.background_plate import BackgroundPlate


log = logging.getLogger("surveillance.engine.pipeline.pipeline")


def _segment_background(clean_background, median, first_frame, enhancer):
    """The background a mode2 segment starts from, at the written frame size.

    Prefers the learned clean plate, then the median plate, then black.
    The clean plate is always stored at source size, so it is upscaled when
    ``enhancer`` is given (only when output is upscaled) and the sizes differ.
    """
    if clean_background is not None:
        raw_bg = clean_background.copy()
    elif median is not None:
        raw_bg = median.copy()
    else:
        raw_bg = np.zeros_like(first_frame)
    if enhancer is not None and raw_bg.shape[:2] != first_frame.shape[:2]:
        return enhancer.upscale_frame(raw_bg)
    return raw_bg


def _refreshed_background(clean_background, current_bg_frame, enhancer, upscale):
    """The new clean plate for an open segment, at the written frame size.

    A plate that still does not match the open segment's size is ignored, so
    the segment keeps its old background.
    """
    fresh = clean_background.copy()
    if upscale and enhancer is not None:
        fresh = enhancer.upscale_frame(fresh)
    return fresh if fresh.shape == current_bg_frame.shape else current_bg_frame


class _RoiSharpener:
    """Sharpen the foreground ROIs of every Nth frame, in place in that frame.

    A patch is only ever written onto the frame it was made from. An earlier
    version sharpened in a background thread and pasted the result onto a
    later frame, so the recording showed moving objects as they looked
    several frames before. Only ROIs that are small enough (<= max_roi_px;
    huge boxes cost area and add little over bicubic) and large enough
    (>= 16 px; tiny chips gain nothing) are sent to the model.
    """

    def __init__(self, enhancer, every_n: int, max_roi_px: int) -> None:
        self.enhancer = enhancer
        self.every_n = max(1, every_n)
        self.max_roi_px = max_roi_px
        self.frame_counter = 0      # counts post-warmup frames with regions

    def step(self, frame, regions):
        """``frame`` with this frame's ROIs sharpened, when it is its turn."""
        self.frame_counter += 1
        # Counter starts at 1, so frames 1, 1+N, 1+2N... are sharpened.
        if (self.frame_counter - 1) % self.every_n:
            return frame
        out = frame
        for r in regions:
            if not (16 <= r.w <= self.max_roi_px and 16 <= r.h <= self.max_roi_px):
                continue
            try:
                out = self.enhancer.upscale_roi(out, (int(r.x), int(r.y), int(r.w), int(r.h)))
            except Exception as exc:  # noqa: BLE001 - any SR backend error; enhancement is optional
                log.debug("Enhancement error (ignored): %s", exc)
        return out


class _Mode2Plate:
    """Mode 2's clean background plate and the quiet-gap bookkeeping behind it.

    Mode 2 needs a clean background to paste the moving patches on. It used
    to come only from a gap with no detections; a scene that never goes fully
    quiet (a swaying branch, busy road) never had one, so mode 2 was patches
    on black and looked exactly like mode 3. ``median`` (see
    motion/background_plate.py) gives a clean plate even when something is
    always moving.

    The clean keyframe is chosen when a quiet gap ends, not during it. That
    lets us pick a frame from before the detected object re-entered the
    scene, instead of the last skipped frame that may still hold a missed
    object. Nothing is learned during warmup or the first second after it,
    where the detector is most likely to briefly miss an object on screen.
    """

    def __init__(self, fps, clean_frames: int, lag_frames: int, guard_frames: int) -> None:
        self.clean_frames = clean_frames
        self.lag_frames = lag_frames
        self.guard_frames = guard_frames
        self.last_clean = None
        # Learns from every second source frame.
        self.median = BackgroundPlate(fps, every_nth=2)
        self._refresh_frames = max(1, int(round((fps or 25) * 4)))
        self._frames_since = 0
        self._streak = 0
        self._buffer = deque(maxlen=max(1, lag_frames + 1))

    def forget(self) -> None:
        """Drop everything learned: it shows a view the camera has left."""
        self.last_clean = None
        self.median.clear()
        self._streak = self._frames_since = 0
        self._buffer.clear()

    def restart(self, background) -> None:
        """Start the plate again from the model's picture of the new view."""
        self.last_clean = background.copy()
        self.median.restart(background)

    def learn(self, frame, exclude=()) -> None:
        self.median.learn(frame, exclude)

    def track(self, frame, target_detected, post_warmup_count, segment_open,
              current_bg_frame, enhancer, upscale_output):
        """Advance the quiet-gap state for one frame; return the segment's background."""
        if post_warmup_count <= self.guard_frames:
            self._streak = 0
            self._buffer.clear()
        elif target_detected:
            if self._streak >= self.clean_frames and self._buffer:
                lag_index = max(0, len(self._buffer) - self.lag_frames - 1)
                self.last_clean = self._buffer[lag_index].copy()
                self._frames_since = 0
                if segment_open and current_bg_frame is not None:
                    current_bg_frame = _refreshed_background(
                        self.last_clean, current_bg_frame, enhancer, upscale_output)
            self._streak = 0
            self._buffer.clear()
        else:
            self._streak += 1
            # No copy needed: every read returns a fresh array and a skipped
            # frame is never modified after this point.
            self._buffer.append(frame)
        # No quiet gap for a while: refresh the plate from the median so
        # lighting changes still show up.
        self._frames_since += 1
        if (segment_open and current_bg_frame is not None
                and self._frames_since >= self._refresh_frames
                and self.median.image() is not None):
            self._frames_since = 0
            refreshed = self.median.image()
            if upscale_output and enhancer is not None:
                refreshed = enhancer.upscale_frame(refreshed)
            if refreshed.shape == current_bg_frame.shape:
                current_bg_frame = refreshed
        return current_bg_frame
