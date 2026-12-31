"""
Labelled tracks, the way CVAT thinks of them.

A track is one object with a few keyframes. Each key is
``[seconds, x, y, w, h, out]`` with the box in fractions of the frame. Between
two keys the box slides from one to the other. A key with ``out`` = 1 means
the object is not there from that moment until its next key.
"""
from __future__ import annotations

import math

SEED_GAP = 3.0          # a longer hole in a scanned track means it left the picture
MAX_TRACKS = 5000
MAX_KEYS = 200_000
_LABEL_CHARS = 40


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def _key(raw) -> list:
    if not isinstance(raw, (list, tuple)) or len(raw) != 6:
        raise ValueError("a key is [seconds, x, y, w, h, out]")
    try:
        values = [float(v) for v in raw[:5]]
    except TypeError as exc:
        raise ValueError("a key holds something that is not a number") from exc
    if not all(math.isfinite(v) for v in values):
        raise ValueError("a key holds a number that is not finite")
    seconds, x, y, w, h = values
    x, y = _clamp(x, 0.0, 1.0), _clamp(y, 0.0, 1.0)
    return [round(max(seconds, 0.0), 3), round(x, 4), round(y, 4),
            round(_clamp(w, 0.0, 1.0 - x), 4), round(_clamp(h, 0.0, 1.0 - y), 4), int(bool(raw[5]))]


def clean(tracks) -> list[dict]:
    """Tracks as sent by the editor, checked and put in order. ValueError if not usable."""
    if not isinstance(tracks, list) or len(tracks) > MAX_TRACKS:
        raise ValueError("too many tracks, or not a list")
    total, out = 0, []
    for track in tracks:
        if not isinstance(track, dict) or not isinstance(track.get("keys"), list):
            raise ValueError("a track needs keys")
        total += len(track["keys"])
        if total > MAX_KEYS:
            raise ValueError("too many keys")
        label = "".join(c for c in str(track.get("label", "")) if c.isprintable()).strip()
        # Two keys at one moment: the later one wins.
        keys = {key[0]: key for key in map(_key, track["keys"])}
        if keys:
            out.append({"id": len(out) + 1, "label": label[:_LABEL_CHARS] or "object",
                        "keys": [keys[t] for t in sorted(keys)]})
    return out


def box_at(keys: list, seconds: float) -> list | None:
    """[x, y, w, h] at ``seconds``, or None when the object is not there."""
    before = after = None
    for key in keys:
        if key[0] <= seconds + 1e-3:
            before = key
        else:
            after = key
            break
    if before is None or before[5]:
        return None
    if after is None or after[5] or abs(before[0] - seconds) < 2e-3:
        return before[1:5]
    share = (seconds - before[0]) / (after[0] - before[0])
    return [a + (b - a) * share for a, b in zip(before[1:5], after[1:5])]


def from_scan(name: str, path: list, every: float, duration: float) -> dict:
    """A track from the boxes a Deep search scan saw, ``[seconds, x, y, w, h]`` each."""
    keys = []
    for index, (seconds, *box) in enumerate(path):
        keys.append([seconds, *box, 0])
        after = path[index + 1][0] if index + 1 < len(path) else None
        gone = after is None or after - seconds > SEED_GAP
        if gone and seconds + every < duration:
            keys.append([seconds + every, *box, 1])
    return {"label": name, "keys": keys}
