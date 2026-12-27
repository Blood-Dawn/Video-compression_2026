"""
Camera shake and camera movement, measured against a fixed reference frame.

The background model assumes a pixel always looks at the same spot. A camera
that wobbles by even one pixel breaks that: every hard edge in the scene (a
parked car, a fence, a window) reads as motion, so modes 1 to 3 keep still
objects in one frame and drop them in the next.

This tracks fixed points from a reference frame and reports how far the camera
has drifted from it, so the caller can line each frame up before background
subtraction. Only detection uses the lined up copy. The saved pixels stay the
ones the camera recorded.

Author: Bloodawn (KheivenD), 2026-12-27.
"""

from __future__ import annotations

import cv2
import numpy as np

# Motion is measured on a copy this wide. Sub-pixel tracking keeps the error
# well under one source pixel and costs a few milliseconds a frame.
_WORK_WIDTH = 640
_MAX_POINTS = 300
_MIN_POINTS = 25
_MIN_INLIER_SHARE = 0.35

# A camera counts as shaky after this many frames have been off the reference
# by more than _SHAKE_PX source pixels. Steady cameras measure under that, so
# their frames are never touched.
_SHAKE_PX = 0.8
_SHAKE_FRAMES = 3

# Further than this from the reference (share of the frame width), the camera
# has been panned, tilted or knocked: lining frames up no longer helps.
_MOVED_SHARE = 0.04
# Tracking can also fail outright after a big move. It counts as a move only if
# the picture itself no longer resembles the reference; a light switching or a
# dark, noisy frame keeps a high correlation.
_SAME_VIEW_CORRELATION = 0.5
# Frames of failed tracking on the same view before taking a new reference.
_REANCHOR_AFTER = 60


def _to_3x3(m: np.ndarray) -> np.ndarray:
    return np.vstack([m, [0.0, 0.0, 1.0]])


class CameraShake:
    """Call update() once per frame.

    It returns the 2x3 matrix that maps reference coordinates to this frame's
    coordinates, or None while the camera holds still. After update(),
    ``moved`` is True if the view changed too much to line up, in which case
    the reference has been reset to this frame.
    """

    def __init__(self) -> None:
        self.shaky = False
        self.moved = False
        self._off_frames = 0
        self._failed_frames = 0
        self._reference = None
        self._points = None
        self._thumb = None
        self._offset = np.eye(3)   # carries the line up across a new reference
        self._last = np.eye(3)

    def reset(self) -> None:
        """Forget the reference. The next frame becomes it."""
        self._reference = self._points = self._thumb = None
        self._offset = np.eye(3)
        self._last = np.eye(3)
        self._failed_frames = 0

    def _anchor(self, gray: np.ndarray) -> None:
        points = cv2.goodFeaturesToTrack(gray, _MAX_POINTS, 0.01, 8)
        if points is None or len(points) < _MIN_POINTS:
            return   # too plain to track (black or blank frame); try the next
        self._reference, self._points = gray, points
        self._thumb = cv2.resize(gray, (160, 90))
        self._failed_frames = 0

    def _track(self, gray: np.ndarray):
        """Reference-to-current transform at working scale, or None."""
        found, status, _ = cv2.calcOpticalFlowPyrLK(
            self._reference, gray, self._points, None, winSize=(21, 21), maxLevel=3)
        ok = status.ravel() == 1
        if ok.sum() < _MIN_POINTS:
            return None
        m, inliers = cv2.estimateAffinePartial2D(
            self._points[ok], found[ok], method=cv2.RANSAC, ransacReprojThreshold=1.0)
        if m is None or inliers.sum() < max(_MIN_POINTS, _MIN_INLIER_SHARE * ok.sum()):
            return None
        return m

    def _same_view(self, gray: np.ndarray) -> bool:
        thumb = cv2.resize(gray, (160, 90))
        score = cv2.matchTemplate(thumb, self._thumb, cv2.TM_CCOEFF_NORMED)[0, 0]
        return bool(score >= _SAME_VIEW_CORRELATION)

    def update(self, frame: np.ndarray) -> np.ndarray | None:
        self.moved = False
        height, width = frame.shape[:2]
        scale = min(1.0, _WORK_WIDTH / width)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        if scale < 1.0:
            gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        if self._reference is None or self._reference.shape != gray.shape:
            self._anchor(gray)
            return self._current()

        m = self._track(gray)
        if m is None:
            if not self._same_view(gray):
                return self._declare_moved(gray)
            self._failed_frames += 1
            if self._failed_frames >= _REANCHOR_AFTER:
                self._offset = self._last.copy()
                self._anchor(gray)
            return self._current()

        self._failed_frames = 0
        full = _to_3x3(m)
        full[:2, 2] /= scale
        total = full @ self._offset
        centre = np.array([width / 2.0, height / 2.0, 1.0])
        shift = float(np.linalg.norm((total @ centre - centre)[:2]))
        if shift > _MOVED_SHARE * width:
            return self._declare_moved(gray)
        self._last = total
        if shift > _SHAKE_PX and not self.shaky:
            self._off_frames += 1
            self.shaky = self._off_frames >= _SHAKE_FRAMES
        return self._current()

    def _declare_moved(self, gray: np.ndarray) -> None:
        self.reset()
        self._anchor(gray)
        self.moved = True
        return None

    def _current(self) -> np.ndarray | None:
        return self._last[:2].astype(np.float32) if self.shaky else None
