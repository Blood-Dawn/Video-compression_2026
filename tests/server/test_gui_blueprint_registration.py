"""
tests/server/test_gui_blueprint_registration.py

Guard test for the M1 TASK 1.3 blueprint split.

The 48 routes that used to live in surveillance/server/app.py were carved into 12 blueprints
under surveillance.server.routes. This pins:
  * the exact route count (48 non-static rules),
  * every expected URL is registered under the correct blueprint,
  * every `/api/...` (and /media) URL the dashboard's index.html fetches is
    served by a registered route - so a renamed/dropped route can't silently
    break the frontend (its only contract is the URL string).

Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - blueprint guard).
"""

import re
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.server.app import app as flask_app  # noqa: E402

# Authoritative inventory: rule -> blueprint that must own it.
EXPECTED = {
    "/": "ui",
    "/api/status": "pipeline",
    "/api/jobs/recent": "pipeline",
    "/api/start": "pipeline",
    "/api/stop": "pipeline",
    "/api/codecs": "pipeline",
    "/api/segments": "files",
    "/api/storage": "files",
    "/api/scan_videos": "files",
    "/media/<path:rel_path>": "files",
    "/api/media_debug": "files",
    "/api/media": "files",
    "/api/browse": "files",
    "/api/open_folder": "files",
    "/api/upload": "files",
    "/api/segments/clear": "files",
    "/api/segments/hide_one": "files",
    "/api/segments/cleanup_missing": "files",
    "/api/logs": "sse",
    "/api/dev/output": "dev",
    "/api/dev/open_logs": "dev",
    "/api/query_segments": "queries",
    "/api/nl_search": "queries",
    "/api/visual_search": "visual_search",
    "/api/visual_search/status": "visual_search",
    "/api/visual_search/setup": "visual_search",
    "/api/visual_search/index": "visual_search",
    "/api/visual_search/image": "visual_search",
    "/api/visual_search/thumb": "visual_search",
    "/api/deep_search": "deep_search",
    "/api/deep_search/status": "deep_search",
    "/api/deep_search/setup": "deep_search",
    "/api/deep_search/scan": "deep_search",
    "/api/deep_search/cancel": "deep_search",
    "/api/deep_search/forget": "deep_search",
    "/api/deep_search/auto": "deep_search",
    "/api/deep_search/thumb": "deep_search",
    "/api/labels": "labeling",
    "/api/labels/frame": "labeling",
    "/api/labels/export": "labeling",
    "/api/vehicles": "known_vehicles",
    "/api/vehicles/known": "known_vehicles",
    "/api/vehicles/known/<plate>": "known_vehicles",
    "/api/vehicles/scan": "known_vehicles",
    "/api/daily_summary": "queries",
    "/api/busiest": "queries",
    "/api/detections_by_hour": "queries",
    "/api/demo": "demo",
    "/api/demo/status": "demo",
    "/api/demo/search_debug": "demo",
    "/api/demo/history": "demo",
    "/api/hls/start": "hls",
    "/api/hls/stop": "hls",
    "/api/hls/status": "hls",
    "/api/hls/latency": "hls",
    "/api/hls/<camera_id>/playlist.m3u8": "hls",
    "/api/hls/<camera_id>/<path:ts_file>": "hls",
    "/api/rtsp/status": "rtsp",
    "/api/rtsp/download": "rtsp",
    "/api/rtsp/start": "rtsp",
    "/api/rtsp/stop": "rtsp",
    "/api/rtsp/push": "rtsp",
    "/api/rtsp/stop_push": "rtsp",
    "/api/system_metrics": "metrics",
    "/api/gpu_info": "metrics",
    "/api/network_info": "metrics",
    "/api/enhance/plates/status": "plates",
    "/api/enhance/benchmark": "plates",
    "/api/enhance/plates": "plates",
    "/api/enhance/plates/model": "plates",
    "/api/presets": "presets",
    "/api/detect_content": "presets",
    "/api/config/import": "presets",
    "/api/config/export": "presets",
    "/api/gdrive/detect": "presets",
    "/api/keygen": "encryption",
    "/api/decrypt": "encryption",
    "/api/encrypt": "encryption",
    "/api/cameras/discover": "cameras",
    "/api/cameras/rtsp_url": "cameras",
    "/api/usage_stats": "usage",
    "/api/usage_stats/consent": "usage",
    "/api/setup/state": "setup",
    "/api/setup/destinations": "setup",
    "/api/setup/choose": "setup",
    "/api/setup/reset": "setup",
    "/api/setup/dependencies": "setup",
    "/api/library/folder": "library",
    "/api/library/videos": "library",
    "/api/library/browse_folder": "library",
    "/api/library/list_dirs": "library",
    "/api/library/meta": "library",
    "/api/library/thumb": "library",
    "/api/library/file": "library",
    "/api/library/boxes": "library",
    "/api/library/compress": "library",
    "/api/library/delete": "library",
    "/api/library/trash": "library",
    "/api/library/encrypted": "library",
    "/api/library/enc_file": "library",
    "/api/library/trash/restore": "library",
    "/api/library/trash/purge": "library",
    "/api/autocompress/start": "autocompress",
    "/api/autocompress/stop": "autocompress",
    "/api/autocompress/status": "autocompress",
    "/api/autocompress/scan_now": "autocompress",
    "/api/retention": "autocompress",
    "/api/retention/purge_now": "autocompress",
    # M0.10: device tokens for the mobile client.
    "/api/auth/tokens": "tokens",
    "/api/auth/tokens/<token_id>": "tokens",
    "/api/auth/tokens/revoke_all": "tokens",
    # M0.6: capabilities probe (registered in BOTH editions).
    "/api/capabilities": "capabilities",
    # M2.3: compression savings summary.
    "/api/savings": "savings",
    "/api/live_metrics": "metrics",
    "/api/analysis/start": "analysis",
    "/api/analysis/<job_id>": "analysis",
    "/api/analysis/<job_id>/export.<kind>": "analysis",
    "/api/segment-plan": "savings",
    "/api/security-cam": "security_cam",
    # R5 5.6/5.7: zones config + behavior events.
    "/api/zones": "events",
    "/api/events/recent": "events",
    # R6 Track B: chunked resumable upload.
    "/api/upload/begin": "ingest",
    "/api/upload/status": "ingest",
    "/api/upload/chunk": "ingest",
    "/api/upload/finish": "ingest",
    "/api/upload/limit": "ingest",
    "/api/upload/arrivals": "ingest",
    "/api/upload/folder": "ingest",
    # R6 Track C: closed-app push settings.
    "/api/push/config": "push",
    "/api/push/test": "push",
    # Planner 6.9: a device registers its OWN push endpoint.
    "/api/push/endpoint": "push",
    # Fall Week 3: zone-editor still (3.6), outbound webhook settings (3.9),
    # desktop update check (3.17).
    "/api/zones/frame": "events",
    "/api/webhook/config": "webhook",
    "/api/webhook/test": "webhook",
    "/api/setup/update_check": "setup",
    # Fall 3.18: the actual auto-update pipeline (download + verify +
    # install) behind the Fall 3.17 check above.
    "/api/update/status": "update",
    "/api/update/download": "update",
    "/api/update/install": "update",
    # 2026-10-01 live-camera/competitive-gap pass: quiet-period timelapse
    # summary generation.
    "/api/timelapse": "timelapse",
}

EXPECTED_BLUEPRINTS = {
    "visual_search",
    "deep_search", "labeling",
    "known_vehicles",
    "ui", "sse", "metrics", "presets", "encryption", "plates",
    "queries", "rtsp", "demo", "hls", "files", "pipeline", "cameras", "usage",
    "setup", "library", "autocompress",
    "tokens",          # M0.10: device-token management for the mobile client
    "capabilities",    # M0.6: capabilities probe for the mobile client
    "analysis",
    "savings",         # M2.3: compression savings summary
    "security_cam",    # Demo branch: phone as a camera, compressed here
    "events",          # R5 5.6/5.7: zones config + behavior events
    "ingest",          # R6 Track B: chunked resumable upload
    "push",            # R6 Track C: closed-app push settings
    "webhook",         # Fall Week 3 TASK 3.9: outbound webhook settings
    "update",          # Fall 3.18: auto-update download + verify + install
    "timelapse",       # 2026-10-01: quiet-period timelapse summary generation
    "dev",             # 2026-12-30: Dev tab (terminal output and log paths)
}


def _rules():
    return {r.rule: r for r in flask_app.url_map.iter_rules() if r.endpoint != "static"}


def test_route_count():
    # 73 through v2.2.0.dev0, then +3 unique rule strings for M0.10 device
    # tokens (/api/auth/tokens carries both GET and POST, so the four routes
    # collapse to three keys here), then +1 for the M0.6 capabilities probe,
    # then +1 for /api/nl_search (R5 TASK 5.4, 2026-08-16), then +2 for
    # /api/zones (GET+POST, one rule) and /api/events/recent (R5 5.6/5.7),
    # then +4 for the R6 chunked-upload routes, then +2 for the R6 Track C
    # push routes (/api/push/config carries GET+POST on one rule), then +4 for
    # planner 6.9's /api/push/endpoint, the Fall Week 3 routes (/api/zones/frame, /api/webhook/config with
    # GET+POST on one rule, /api/webhook/test, /api/setup/update_check), then
    # +3 for the Fall 3.18 auto-update pipeline (/api/update/status,
    # /api/update/download, /api/update/install), then +1 for the 2026-10-01
    # competitive-gap pass's /api/timelapse (quiet-period summary generation),
    # then +1 for /api/upload/limit (GET+POST on one rule, upload size cap),
    # then +2 for /api/upload/arrivals and /api/upload/folder (phone uploads),
    # then +5 for /api/visual_search (status, setup, index, thumb),
    # then +4 for /api/vehicles (list, add, remove, scan),
    # then +2 for /api/dev/output and /api/dev/open_logs (Dev tab),
    # then +3 for /api/analysis (start, status, export),
    # then +1 for /api/enhance/plates/model (GET+POST on one rule),
    # then +1 for /api/live_metrics,
    # then +3 for /api/labels (GET+POST on one rule), its frame and its export.
    rules = _rules()
    assert len(rules) == 139, f"expected 139 non-static routes, got {len(rules)}: {sorted(rules)}"


def test_all_blueprints_registered():
    assert set(flask_app.blueprints) == EXPECTED_BLUEPRINTS


@pytest.mark.parametrize("rule,blueprint", sorted(EXPECTED.items()))
def test_expected_route_registered_under_right_blueprint(rule, blueprint):
    rules = _rules()
    assert rule in rules, f"route {rule!r} is not registered"
    endpoint = rules[rule].endpoint
    assert endpoint.split(".")[0] == blueprint, (
        f"{rule!r} is on blueprint {endpoint.split('.')[0]!r}, expected {blueprint!r}"
    )


def test_no_unexpected_routes():
    rules = _rules()
    extra = set(rules) - set(EXPECTED)
    assert not extra, f"unexpected routes registered: {sorted(extra)}"


def test_index_html_fetches_are_all_served():
    """Every /api or /media URL fetched by the dashboard resolves to a route."""
    web = SRC / "surveillance" / "server" / "web"
    # The dashboard code moved from index.html into static/js (vendor excluded).
    sources = [web / "templates" / "index.html"]
    sources += [p for p in sorted((web / "static" / "js").rglob("*.js")) if "vendor" not in p.parts]
    html = "\n".join(p.read_text(encoding="utf-8") for p in sources)
    # Collect URL-ish literals beginning with /api or /media, trimming JS
    # template params (${...}) and query strings to the static prefix.
    found = set()
    for m in re.finditer(r"['\"`](/(?:api|media)[a-zA-Z0-9_/.\-]*)", html):
        url = m.group(1)
        found.add(url)
    assert len(found) > 50, f"scan found only {len(found)} URLs; the dashboard sources moved again?"
    # Build a matcher: a fetched URL is "served" if it equals a registered rule
    # or shares the registered rule's static prefix (for <param> rules).
    registered = set(_rules())
    static_prefixes = []
    for rule in registered:
        prefix = rule.split("<")[0].rstrip("/")
        static_prefixes.append((prefix, rule))

    unserved = []
    for url in sorted(found):
        if url in registered:
            continue
        # match against a parametrized rule's static prefix
        if any(url == p or url.startswith(p + "/") for p, _ in static_prefixes if p):
            continue
        unserved.append(url)
    assert not unserved, f"index.html fetches URLs with no registered route: {unserved}"
