"""Separating camera motion from object motion between two frames.

One reason to change: the compensation maths.
"""



# Centroids that moved farther than this between frames are treated as a
# different blob, not motion.
_MAX_CENTROID_JUMP_PX = 80


def _match_motion_vectors(curr: list, prev: list) -> list:
    """Greedy nearest-centroid match of this frame's centroids to the last frame's.

    Returns one (dx, dy) per current centroid whose nearest previous centroid
    is closer than _MAX_CENTROID_JUMP_PX.
    """
    max_d2 = _MAX_CENTROID_JUMP_PX ** 2
    vecs = []
    for cx, cy in curr:
        best_dx, best_dy, best_d2 = 0, 0, float("inf")
        for px, py in prev:
            d2 = (cx - px) ** 2 + (cy - py) ** 2
            if d2 < best_d2:
                best_d2, best_dx, best_dy = d2, cx - px, cy - py
        if best_d2 < max_d2:
            vecs.append((best_dx, best_dy))
    return vecs


def _compensate_camera_motion(frame_vecs: list) -> list:
    """Subtract this frame's median (dx, dy) from each object motion vector.

    When a handheld camera pans, every object appears to move together, and
    detect_scene_type()'s direction-diversity heuristic would read that as
    independent traffic (an "intersection"). After subtracting the median,
    objects moving with the camera sit near zero and only motion relative to
    the others remains. With fewer than 2 vectors there is nothing to compare,
    so they pass through unchanged.
    """
    if len(frame_vecs) < 2:
        return list(frame_vecs)
    med_dx = sorted(v[0] for v in frame_vecs)[len(frame_vecs) // 2]
    med_dy = sorted(v[1] for v in frame_vecs)[len(frame_vecs) // 2]
    return [(dx - med_dx, dy - med_dy) for dx, dy in frame_vecs]
