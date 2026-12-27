"""
Two checks around the plate detector, for what it gets wrong on street cameras.

Burned-in captions and road signs look enough like plates to be boxed. They
never move and are not on a vehicle, which is how they are told apart from a
parked car's plate. White-on-black plates read badly as they are, so they are
also read inverted.
"""
from __future__ import annotations

import logging
from typing import Callable

import cv2
import numpy as np

from surveillance.engine.search.tracks import VEHICLES, iou

log = logging.getLogger(__name__)

_SAME_SPOT = 0.6    # box overlap between frames that counts as not having moved
_FIXED_AFTER = 3    # sightings in one spot before it is questioned
_CHECKS = 3         # frames looked at for a vehicle under such a spot

Box = tuple[int, int, int, int]  # x1, y1, x2, y2
VehicleFinder = Callable[[np.ndarray], list[Box]]


def is_light_on_dark(crop: np.ndarray) -> bool:
    """True when the bright pixels are the minority: light characters on a dark
    plate. Taken from the crop's own two tones, so a dim picture does not count."""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return bool(mask.mean() < 127)


def deep_search_vehicles() -> VehicleFinder | None:
    """Vehicle boxes from the Deep search detector, or None when its model has
    not been downloaded."""
    from surveillance.engine.search import model_files
    from surveillance.engine.search.object_detector import DFineDetector
    if not model_files.detector_path().is_file():
        return None
    try:
        detector = DFineDetector(model_files.detector_path(), confidence=0.35)
    except Exception as exc:  # noqa: BLE001 - a broken model must not stop plate reading
        log.warning("Vehicle check for plates unavailable: %s", exc)
        return None
    wanted = (*VEHICLES, "motorcycle")
    return lambda frame: [item.box for item in detector.infer(frame) if item.name in wanted]


class _Spot:
    def __init__(self, box: Box):
        self.box = box
        self.seen: set[int] = set()
        self.on_vehicle: list[bool] = []


class FixedTextFilter:
    """Follows where plate boxes show up, to find the ones that are not plates."""

    def __init__(self, find_vehicles: VehicleFinder | None):
        self._find = find_vehicles
        self._spots: list[_Spot] = []
        self._frame_vehicles: tuple[int, list[Box]] = (-1, [])

    def see(self, frame: np.ndarray, frame_idx: int, box: Box) -> _Spot:
        spot = next((s for s in self._spots if iou(s.box, box) >= _SAME_SPOT), None)
        if spot is None:
            spot = _Spot(box)
            self._spots.append(spot)
        if frame_idx not in spot.seen:
            spot.seen.add(frame_idx)
            self._check(spot, frame, frame_idx)
        return spot

    def _check(self, spot: _Spot, frame: np.ndarray, frame_idx: int) -> None:
        if (self._find is None or len(spot.seen) < _FIXED_AFTER
                or len(spot.on_vehicle) >= _CHECKS):
            return
        if self._frame_vehicles[0] != frame_idx:
            self._frame_vehicles = (frame_idx, self._find(frame))
        x, y = (spot.box[0] + spot.box[2]) / 2, (spot.box[1] + spot.box[3]) / 2
        spot.on_vehicle.append(any(x1 <= x <= x2 and y1 <= y <= y2
                                   for x1, y1, x2, y2 in self._frame_vehicles[1]))

    @staticmethod
    def is_fixed_text(spot: _Spot) -> bool:
        """Never moved, and mostly with no vehicle under it."""
        return bool(spot.on_vehicle) and 2 * sum(spot.on_vehicle) < len(spot.on_vehicle)

    def dropped(self) -> int:
        return sum(self.is_fixed_text(spot) for spot in self._spots)
