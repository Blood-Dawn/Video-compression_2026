"""
Write labels in formats other tools read: CVAT for video 1.1 (XML) and COCO (JSON).

Both count in frames, so seconds are turned into frame numbers with the
video's frame rate.
"""
from __future__ import annotations

import json
from typing import Iterator
from xml.sax.saxutils import escape, quoteattr

from surveillance.engine.labeling.tracks import box_at


def _frames(keys: list, fps: float, total: int) -> Iterator[tuple[int, list, bool, bool]]:
    """(frame, box, outside, keyframe) for every frame a CVAT track lists."""
    marks = {min(round(key[0] * fps), total - 1): key for key in keys}
    shown = None
    for frame in range(min(marks), total):
        key = marks.get(frame)
        if key is not None:
            box = None if key[5] else key[1:5]
        else:
            box = box_at(keys, frame / fps)
        if box is not None:
            shown = box
            yield frame, box, False, key is not None
        elif shown is not None:
            # CVAT marks the end of a stretch with one box flagged outside.
            yield frame, shown, True, True
            shown = None


def _pixels(box: list, width: int, height: int) -> tuple[float, float, float, float]:
    x, y, w, h = box
    return x * width, y * height, (x + w) * width, (y + h) * height


def cvat_xml(tracks: list[dict], video: dict) -> str:
    """``video`` has name, width, height, fps and frames."""
    width, height, fps, total = video["width"], video["height"], video["fps"], video["frames"]
    labels = "".join(f"<label><name>{escape(name)}</name><attributes></attributes></label>"
                     for name in sorted({t["label"] for t in tracks}))
    lines = ['<?xml version="1.0" encoding="utf-8"?>', "<annotations>", "<version>1.1</version>",
             f"<meta><task><name>{escape(video['name'])}</name><size>{total}</size>"
             "<mode>interpolation</mode><start_frame>0</start_frame>"
             f"<stop_frame>{total - 1}</stop_frame><labels>{labels}</labels>"
             f"<original_size><width>{width}</width><height>{height}</height></original_size>"
             f"<source>{escape(video['name'])}</source></task></meta>"]
    for number, track in enumerate(tracks):
        lines.append(f'<track id="{number}" label={quoteattr(track["label"])} source="manual">')
        for frame, box, outside, keyframe in _frames(track["keys"], fps, total):
            x1, y1, x2, y2 = _pixels(box, width, height)
            lines.append(f'<box frame="{frame}" outside="{int(outside)}" occluded="0" '
                         f'keyframe="{int(keyframe)}" xtl="{x1:.2f}" ytl="{y1:.2f}" '
                         f'xbr="{x2:.2f}" ybr="{y2:.2f}" z_order="0"></box>')
        lines.append("</track>")
    lines.append("</annotations>")
    return "\n".join(lines) + "\n"


def coco_json(tracks: list[dict], video: dict) -> str:
    width, height = video["width"], video["height"]
    names = sorted({t["label"] for t in tracks})
    images, boxes = {}, []
    for number, track in enumerate(tracks, 1):
        for frame, box, outside, _ in _frames(track["keys"], video["fps"], video["frames"]):
            if outside:
                continue
            x1, y1, x2, y2 = _pixels(box, width, height)
            images[frame] = {"id": frame + 1, "file_name": f"frame_{frame:06d}.jpg",
                             "width": width, "height": height}
            size = [round(v, 2) for v in (x1, y1, x2 - x1, y2 - y1)]
            boxes.append({"id": len(boxes) + 1, "image_id": frame + 1,
                          "category_id": names.index(track["label"]) + 1, "bbox": size,
                          "area": round(size[2] * size[3], 2), "iscrowd": 0,
                          "attributes": {"track_id": number}})
    return json.dumps({"images": [images[f] for f in sorted(images)], "annotations": boxes,
                       "categories": [{"id": i, "name": n} for i, n in enumerate(names, 1)]})
