"""
D-FINE-M (Apache 2.0) on ONNX Runtime, the detector behind Deep search.

The pipeline's YOLOv8-nano is built to keep up with a live camera. A search
runs afterwards, so it can afford a model that finds small, distant and partly
hidden cars and people that the live one misses.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from surveillance.engine.onnx_runtime import create_session
from surveillance.engine.search import changes
from surveillance.engine.search.tracks import VEHICLES, iou

_SIZE = 640
_SAME_BOX = 0.7     # overlap above which "car" and "truck" are one vehicle
_MIN_LONG, _MIN_SHORT = 16, 6    # smaller than this is an unrecognisable blob
# A distant car shrinks to a few pixels when a whole 1920-wide picture is squeezed
# into the model, so larger pictures are also looked at in overlapping pieces.
_TILE_FROM_WIDTH = 960
_COLUMNS, _ROWS = 3, 2
_TILE_W, _TILE_H = 0.375, 0.556   # share of the picture one piece covers
# Without a graphics card a scan reads each piece at this size instead of 640.
# A piece of a 1280-wide picture is 480 pixels wide, so it loses nothing there.
_QUICK_SIZE = 480
_PIECE_LARGEST = 0.3  # taller than this share of a piece: the whole picture sees it better
_CUT = 2            # pixels: a box this close to an inner piece edge was cut by it
_COVERED = 0.85     # share of the smaller box inside another of the same kind
_SAME_SEEN = 0.55   # overlap above which two sightings of one kind are one object
# Index in the model's output -> the name Deep search stores.
CLASSES = {0: "person", 1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck",
           15: "cat", 16: "dog"}


@dataclass(frozen=True)
class Found:
    name: str
    score: float
    box: tuple[int, int, int, int]  # x1, y1, x2, y2 in frame pixels


class DFineDetector:
    quick_pieces = False

    def __init__(self, path: str | Path, confidence: float = 0.5, options=None,
                 quick_pieces: bool = False):
        """``quick_pieces``: on the CPU, read the close-up pieces smaller, and in
        a video only those that changed. A graphics card always reads all of them
        at full size."""
        self._session = create_session(path, options=options)
        self.confidence = confidence
        self.quick_pieces = quick_pieces

    def _quick(self) -> bool:
        # Asked every time: a failing graphics card drops to the CPU mid-scan.
        return self.quick_pieces and self._session.get_providers()[0] == "CPUExecutionProvider"

    def for_video(self) -> Callable[[np.ndarray], list[Found]]:
        """``infer`` for the frames of one video, in order."""
        memory: dict = {}
        return lambda frame: self.infer(frame, memory)

    def infer(self, frame: np.ndarray, memory: dict | None = None) -> list[Found]:
        """``memory`` holds what each piece showed when it was last read."""
        height, width = frame.shape[:2]
        areas = [(0, 0, width, height), *tiles(width, height)]
        pieces = list(range(1, len(areas)))
        if self._quick():
            read = {0: self._read(frame, areas[:1], _SIZE)[0]}
            read.update(self._read_changed(frame, areas, pieces, memory))
        else:
            read = dict(enumerate(self._read(frame, areas, _SIZE)))
        seen: list[tuple[int, Found]] = []
        for piece, (x1, y1, x2, y2) in enumerate(areas):
            for item in read[piece]:
                if not _cut_off(item.box, (x1, y1, x2, y2), width, height):
                    bx1, by1, bx2, by2 = item.box
                    # Pieces are for small things. Their view of a big one is often
                    # a part of it, which would show up as a second object.
                    if piece and by2 - by1 > _PIECE_LARGEST * (y2 - y1):
                        continue
                    seen.append((piece, Found(item.name, item.score,
                                              (bx1 + x1, by1 + y1, bx2 + x1, by2 + y1))))
        return _merge(seen)

    def _read(self, frame: np.ndarray, areas: list, size: int) -> list[list[Found]]:
        """What the model sees in each area, in that area's own pixels."""
        blob = np.concatenate([_blob(frame[y1:y2, x1:x2], size) for x1, y1, x2, y2 in areas])
        logits, boxes = self._session.run(["logits", "pred_boxes"], {"pixel_values": blob})
        return [decode(scores, centres, x2 - x1, y2 - y1, self.confidence)
                for (x1, y1, x2, y2), scores, centres in zip(areas, logits, boxes)]

    def _read_changed(self, frame: np.ndarray, areas: list, pieces: list[int],
                      memory: dict | None) -> dict[int, list[Found]]:
        """``_read`` for the pieces, reusing the answer for one that looks the same."""
        read, todo, looks = {}, [], {}
        thumb = None if memory is None else changes.thumbnail(frame)
        height, width = frame.shape[:2]
        for i in pieces:
            if memory is not None:
                looks[i] = changes.part(thumb, areas[i], width, height)
                then, found, skipped = memory.get(i, (None, [], 0))
                if skipped < changes.RECHECK and not changes.moved(looks[i], then):
                    memory[i] = (then, found, skipped + 1)
                    read[i] = found
                    continue
            todo.append(i)
        if todo:
            for i, found in zip(todo, self._read(frame, [areas[i] for i in todo], _QUICK_SIZE)):
                read[i] = found
                if memory is not None:
                    memory[i] = (looks[i], found, 0)
        return read


# What the VIRAT trained model is better at; it invents people on lamps and signals.
_TRAINED_KINDS = {*VEHICLES, "bicycle", "motorcycle"}
# Its best trade: on city frames 0.6 keeps most of the gain with far fewer false boxes.
_TRAINED_CONFIDENCE = 0.6


class SplitDetector:
    """People and animals from one detector, vehicles and bicycles from another."""

    def __init__(self, people: DFineDetector, vehicles: DFineDetector):
        self.people, self.vehicles = people, vehicles

    def infer(self, frame: np.ndarray) -> list[Found]:
        return self._join(self.people.infer(frame), self.vehicles.infer(frame))

    def for_video(self) -> Callable[[np.ndarray], list[Found]]:
        """``infer`` for the frames of one video; each model remembers its own pieces."""
        people, vehicles = self.people.for_video(), self.vehicles.for_video()
        return lambda frame: self._join(people(frame), vehicles(frame))

    @staticmethod
    def _join(people: list[Found], vehicles: list[Found]) -> list[Found]:
        return ([f for f in people if f.name not in _TRAINED_KINDS]
                + [f for f in vehicles if f.name in _TRAINED_KINDS])


def load_detector(path: str | Path, vehicle_path: str | Path, options=None,
                  quick_pieces: bool = False):
    """The search detector, joined by the vehicle model when that file is there."""
    stock = DFineDetector(path, options=options, quick_pieces=quick_pieces)
    if not Path(vehicle_path).is_file():
        return stock
    vehicles = DFineDetector(vehicle_path, confidence=_TRAINED_CONFIDENCE, options=options,
                             quick_pieces=quick_pieces)
    return SplitDetector(stock, vehicles)


def _blob(image: np.ndarray, size: int) -> np.ndarray:
    small = cv2.resize(image, (size, size), interpolation=cv2.INTER_LINEAR)
    return cv2.cvtColor(small, cv2.COLOR_BGR2RGB).transpose(2, 0, 1)[None].astype(np.float32) / 255.0


def tiles(width: int, height: int) -> list[tuple[int, int, int, int]]:
    """The overlapping pieces (x1, y1, x2, y2) of a picture too big to read whole."""
    if width <= _TILE_FROM_WIDTH:
        return []
    across, down = int(width * _TILE_W), int(height * _TILE_H)
    lefts = [round(i * (width - across) / (_COLUMNS - 1)) for i in range(_COLUMNS)]
    tops = [round(i * (height - down) / (_ROWS - 1)) for i in range(_ROWS)]
    return [(x, y, x + across, y + down) for y in tops for x in lefts]


def _cut_off(box, area, width: int, height: int) -> bool:
    """Whether a piece's inner edge sliced this box; a neighbour has it whole."""
    x1, y1, x2, y2 = area
    return ((x1 > 0 and box[0] < _CUT) or (y1 > 0 and box[1] < _CUT)
            or (x2 < width and box[2] > x2 - x1 - _CUT)
            or (y2 < height and box[3] > y2 - y1 - _CUT))


def _covered(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h / max(smaller, 1)


def _kind(name: str) -> str:
    return "vehicle" if name in VEHICLES else name


def _merge(seen: list[tuple[int, Found]]) -> list[Found]:
    """One box per object: the whole picture and its pieces see many twice.

    Only sightings from different pieces are merged, so a child standing in
    front of an adult, seen in one piece, stays two people.
    """
    kept: list[tuple[int, Found]] = []
    for piece, item in sorted(seen, key=lambda pair: pair[1].score, reverse=True):
        if not any(piece != other_piece and _kind(item.name) == _kind(other.name)
                   and (iou(item.box, other.box) > _SAME_SEEN
                        or _covered(item.box, other.box) > _COVERED)
                   for other_piece, other in kept):
            kept.append((piece, item))
    return [item for _, item in kept]


def decode(logits: np.ndarray, boxes: np.ndarray, width: int, height: int,
           confidence: float) -> list[Found]:
    """Turn the model's scores and centre boxes into frame pixel boxes."""
    scores = 1.0 / (1.0 + np.exp(-logits))
    best = scores.argmax(axis=1)
    out = []
    for i in np.flatnonzero(scores.max(axis=1) >= confidence):
        name = CLASSES.get(int(best[i]))
        if name is None:
            continue
        cx, cy, w, h = boxes[i]
        x1, x2 = (int(np.clip(v * width, 0, width)) for v in (cx - w / 2, cx + w / 2))
        y1, y2 = (int(np.clip(v * height, 0, height)) for v in (cy - h / 2, cy + h / 2))
        if max(x2 - x1, y2 - y1) >= _MIN_LONG and min(x2 - x1, y2 - y1) >= _MIN_SHORT:
            out.append(Found(name, float(scores[i][best[i]]), (x1, y1, x2, y2)))
    return _one_per_vehicle(out)


def _one_per_vehicle(found: list[Found]) -> list[Found]:
    """The model can report one vehicle as two kinds; keep the surer one."""
    kept: list[Found] = []
    for item in sorted(found, key=lambda f: f.score, reverse=True):
        if not any(item.name in VEHICLES and other.name in VEHICLES
                   and iou(item.box, other.box) > _SAME_BOX for other in kept):
            kept.append(item)
    return kept
