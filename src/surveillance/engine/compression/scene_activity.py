"""
Where motion happens in the picture, measured from the foreground boxes.

The grid drives the encoder ROI hints; the score says whether the camera is
really still.

One reason to change: how motion is measured or turned into ROI rectangles.
"""

import numpy as np

# A cell counts as "static" (eligible for addroi degradation) once its decayed
# activity falls BELOW this. A cell that saw one box (1.0) then goes quiet
# decays 1.0 -> 0.5 -> 0.25 and crosses under 0.5 after ~2 idle segments, so
# the *= 0.5 aging actually reclassifies stale motion within a few segments
# (a pure "<= 0.0" test never fires: 0.5**n only underflows to 0 after ~1075
# halvings, making the decay dead). Fail-safe: a currently/recently active
# cell (>= threshold) is always protected at full quality.
_ROI_ACTIVE_THRESH = 0.5


def mark_activity(grid: np.ndarray, boxes, frame_w: int, frame_h: int,
                  score: float) -> float:
    """Mark the cells under this frame's boxes and return the new static score."""
    gh, gw = grid.shape
    touched = np.zeros((gh, gw), dtype=bool)
    for bx, by, bw, bh in (boxes or []):
        c0 = max(0, min(gw - 1, int(bx * gw / frame_w)))
        c1 = max(0, min(gw - 1, int((bx + max(1, bw)) * gw / frame_w)))
        r0 = max(0, min(gh - 1, int(by * gh / frame_h)))
        r1 = max(0, min(gh - 1, int((by + max(1, bh)) * gh / frame_h)))
        grid[r0:r1 + 1, c0:c1 + 1] += 1.0
        touched[r0:r1 + 1, c0:c1 + 1] = True
    # Static score: EMA of the per-frame lit-cell fraction. An empty frame
    # (no boxes) legitimately scores 0 and pulls the average toward static.
    frac = float(touched.sum()) / float(gh * gw)
    alpha = 0.05
    return (1.0 - alpha) * score + alpha * frac


def roi_filters(grid: np.ndarray, segments_seen: int, qoff: float,
                frame_w: int, frame_h: int) -> list[str]:
    """addroi filter instances degrading long-static grid cells."""
    if segments_seen < 2:
        return []
    if grid is None or float(grid.sum()) <= 0.0:
        # No motion observed anywhere yet: nothing is PROVEN active, so
        # degrade nothing (fail-safe direction).
        return []
    # A cell is degradable only once its decayed activity drops below the
    # threshold; recently-active cells stay full quality (fail-safe).
    static_mask = grid < _ROI_ACTIVE_THRESH
    gh, gw = grid.shape
    cell_w = frame_w / gw
    cell_h = frame_h / gh
    filters: list[str] = []
    for row in range(gh):
        run_start = None
        for col in range(gw + 1):
            is_static = col < gw and bool(static_mask[row, col])
            if is_static and run_start is None:
                run_start = col
            elif not is_static and run_start is not None:
                x = int(run_start * cell_w)
                wpx = int((col - run_start) * cell_w)
                y = int(row * cell_h)
                hpx = int(cell_h)
                filters.append(
                    f"addroi=x={x}:y={y}:w={wpx}:h={hpx}:qoffset={qoff:.3f}")
                run_start = None
    # Hard cap: an absurd number of tiny rects means the scene is mostly
    # active anyway; drop ROI rather than build a mile-long filter graph.
    return filters if len(filters) <= 40 else []
