"""Text and boxes drawn onto frames before they are encoded.

One reason to change: how the overlay looks.
"""

import cv2
import numpy as np


def draw_corner_overlay(frame: np.ndarray, mode_label: str, elapsed_s: int,
                        time_text: str | None = None) -> None:
    """Burn a semi-transparent info box into the top-left corner of *frame*.

    Modifies the array in-place. Shows the mode name on the first line and
    a MM:SS elapsed timer on the second. Designed to match the HLS live-stream
    overlay so saved segments and the live preview look identical.

    Args:
        frame:      BGR uint8 numpy array (modified in-place).
        mode_label: Short mode string, e.g. "MODE 0 · 24/7".
        elapsed_s:  Seconds elapsed since the segment started.
    """
    if time_text:
        lines = [mode_label, time_text]
    else:
        mins, secs = divmod(elapsed_s, 60)
        lines = [mode_label, f"{mins:02d}:{secs:02d}"]

    # Scale with the picture so the label stays readable on 1080p and 4K.
    k          = max(1.0, frame.shape[0] / 540.0)
    font       = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = 0.42 * k
    thickness  = max(1, int(round(k)))
    line_h     = int(18 * k)
    padding    = int(6 * k)

    sizes = [cv2.getTextSize(ln, font, font_scale, thickness)[0] for ln in lines]
    box_w = max(sz[0] for sz in sizes) + 2 * padding
    box_h = len(lines) * line_h + 2 * padding

    bx1, by1 = 8, 8
    bx2, by2 = bx1 + box_w, by1 + box_h

    # Darken only the box (corners inclusive, like a filled cv2.rectangle).
    # Blending a black copy of the whole frame gives the same pixels, since
    # 0.55*p + 0.45*p == p outside the box, but costs a full-frame copy and
    # blend on every frame.
    box = frame[by1:by2 + 1, bx1:bx2 + 1]
    if box.size:
        frame[by1:by2 + 1, bx1:bx2 + 1] = cv2.addWeighted(
            np.zeros_like(box), 0.55, box, 0.45, 0)

    y = by1 + padding + line_h - 4
    for ln in lines:
        cv2.putText(frame, ln, (bx1 + padding, y),
                    font, font_scale, (255, 255, 255), thickness, cv2.LINE_AA)
        y += line_h

_MODE_LABELS = {
    "mode0": "MODE 0 - 24/7",
    "mode1": "MODE 1 - EVENT",
    "mode2": "MODE 2 - SMART",
    "mode3": "MODE 3 - OBJ ONLY",
}

#: Box colors (BGR) by what YOLO said is inside; anything else stays green.
_VEHICLES = {"car", "truck", "bus", "motorcycle", "bicycle"}


def _box_color(label: str) -> tuple[int, int, int]:
    name = (label or "").split(" ")[0].lower()
    if name == "person":
        return (0, 165, 255)      # orange
    if name in _VEHICLES:
        return (255, 160, 0)      # blue
    return (0, 255, 0)            # green: moving, not classified


def draw_labeled_boxes(out: np.ndarray, boxes, labels=None) -> None:
    """Draw each ROI box, with its class name (e.g. "person") when known."""
    h, w = out.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    k = max(1.0, h / 540.0)
    fs, th_line = 0.45 * k, max(2, int(round(2 * k)))
    for i, (bx, by, bw, bh) in enumerate(boxes):
        x1, y1 = max(0, bx), max(0, by)
        x2, y2 = min(w, bx + bw), min(h, by + bh)
        if x2 <= x1 or y2 <= y1:
            continue
        label = (labels[i] if labels and i < len(labels) else "") or ""
        color = _box_color(label)
        cv2.rectangle(out, (x1, y1), (x2, y2), color, th_line)
        if label:
            tt = max(1, int(round(k)))
            (tw, th), _ = cv2.getTextSize(label, font, fs, tt)
            ty = y1 - 4 if y1 - th - 6 >= 0 else y1 + th + 4
            cv2.rectangle(out, (x1, ty - th - 3), (x1 + tw + 6, ty + 3), color, -1)
            cv2.putText(out, label, (x1 + 3, ty), font, fs, (0, 0, 0), tt, cv2.LINE_AA)
