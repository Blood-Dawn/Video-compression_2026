"""Zones and track events during a run.

One reason to change: zone or event behaviour.
"""

import logging


log = logging.getLogger("surveillance.engine.pipeline.pipeline")


def _load_zone_event_setup(camera_id: str):
    """Read the per-camera zone and event config once at run start.

    Returns (zone_cfg, event_engine, zone_filter, append_events). A saved
    change applies to the next run. Every failure path only disables the
    feature (all four come back None); it can never take down an encode.
    event_engine is None unless the camera has lines or loiter zones.
    Author: Bloodawn (KheivenD), 2026-08-17 (R5 TASKS 5.6/5.7).
    """
    zone_cfg = None
    event_engine = None
    zone_filter = None
    append_events = None
    try:
        from surveillance.events.zones_config import (load_camera_config as _load_zcfg,
                                        filter_regions as _zone_filter)
        from surveillance.events.track_events import EventEngine as _EventEngine
        from surveillance.events.event_log import append_events as _append_events
        zone_filter = _zone_filter
        append_events = _append_events
        zone_cfg = _load_zcfg(camera_id)
        if zone_cfg["lines"] or zone_cfg["zones"]:
            event_engine = _EventEngine(
                lines=zone_cfg["lines"], zones=zone_cfg["zones"],
                loiter_s=zone_cfg["loiter_s"],
                class_filter=zone_cfg["class_filter"])
            log.info("Behavior events armed: %d line(s), %d loiter zone(s).",
                     len(zone_cfg["lines"]), len(zone_cfg["zones"]))
        if zone_cfg["exclude"]:
            log.info("Zone masks active: %d exclude region(s).",
                     len(zone_cfg["exclude"]))
    except Exception as _zexc:  # noqa: BLE001 - feature must never kill a run
        log.warning("Zones/events config unavailable: %s", _zexc)
        zone_cfg = None
        event_engine = None
    return zone_cfg, event_engine, zone_filter, append_events


def _event_label(label_text: str, class_filter) -> str:
    """One class name for a region whose label may list several ("car, person").

    Prefer a class the engine is filtering on, so a person next to a car still
    raises a person event.
    """
    names = [n.strip().lower() for n in (label_text or "").split(",") if n.strip()]
    for n in names:
        if n in class_filter:
            return n
    return names[0] if names else ""


def _step_events(engine, append_events, regions, frame_w, frame_h, t, output_dir,
                 camera_id, region_labels=None) -> bool:
    """Feed one frame to the behavior event engine. False means it failed."""
    try:
        boxes = [(r.x / frame_w, r.y / frame_h,
                  (r.x + r.w) / frame_w, (r.y + r.h) / frame_h)
                 for r in regions]
        labels = [_event_label((region_labels or {}).get(id(r), ""), engine.class_filter)
                  for r in regions]
        events = engine.step(boxes, t=t, labels=labels)
        if events:
            for e in events:
                log.info("EVENT %s at %s: track %s (%s) dir=%s",
                         e["kind"], e["geometry_id"], e["track_id"],
                         e.get("label") or "?", e.get("direction"))
            append_events(output_dir, events, camera_id=camera_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("Event engine disabled for this run: %s", exc)
        return False
    return True
