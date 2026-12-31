"""
tests/server/test_gui_routes_resolve.py

Guard test for the M1 TASK 1.3 blueprint split: every registered URL pattern
resolves through the Flask url_map to a real endpoint, for the methods it
declares. Catches a blueprint that registers a rule whose view function isn't
actually wired (or a method mismatch) after the carve.

Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - route-resolution guard).
"""

import sys
from pathlib import Path

import pytest
from werkzeug.exceptions import MethodNotAllowed, NotFound
from werkzeug.routing import RequestRedirect

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.server.app import app as flask_app  # noqa: E402

# A concrete sample URL + method for every registered rule (params filled in).
SAMPLES = [
    ("GET", "/"),
    ("GET", "/api/status"),
    ("GET", "/api/jobs/recent"),
    ("POST", "/api/start"),
    ("POST", "/api/stop"),
    ("GET", "/api/codecs"),
    ("GET", "/api/segments"),
    ("GET", "/api/storage"),
    ("GET", "/api/scan_videos"),
    ("GET", "/media/some/file.mp4"),
    ("GET", "/api/media_debug"),
    ("GET", "/api/media"),
    ("GET", "/api/browse"),
    ("POST", "/api/open_folder"),
    ("POST", "/api/upload"),
    ("POST", "/api/segments/clear"),
    ("POST", "/api/segments/hide_one"),
    ("POST", "/api/segments/cleanup_missing"),
    ("GET", "/api/logs"),
    ("GET", "/api/dev/output"),
    ("POST", "/api/dev/open_logs"),
    ("GET", "/api/query_segments"),
    ("GET", "/api/daily_summary"),
    ("GET", "/api/busiest"),
    ("GET", "/api/detections_by_hour"),
    ("POST", "/api/demo"),
    ("GET", "/api/demo/status"),
    ("GET", "/api/demo/search_debug"),
    ("GET", "/api/demo/history"),
    ("POST", "/api/hls/start"),
    ("POST", "/api/hls/stop"),
    ("GET", "/api/hls/status"),
    ("GET", "/api/hls/latency"),
    ("GET", "/api/hls/cam_00/playlist.m3u8"),
    ("GET", "/api/hls/cam_00/seg0.ts"),
    ("GET", "/api/rtsp/status"),
    ("POST", "/api/rtsp/download"),
    ("POST", "/api/rtsp/start"),
    ("POST", "/api/rtsp/stop"),
    ("POST", "/api/rtsp/push"),
    ("POST", "/api/rtsp/stop_push"),
    ("GET", "/api/system_metrics"),
    ("GET", "/api/gpu_info"),
    ("GET", "/api/network_info"),
    ("GET", "/api/enhance/plates/status"),
    ("POST", "/api/enhance/benchmark"),
    ("POST", "/api/enhance/plates"),
    ("GET", "/api/enhance/plates/model"),
    ("POST", "/api/enhance/plates/model"),
    ("GET", "/api/presets"),
    ("POST", "/api/detect_content"),
    ("POST", "/api/config/import"),
    ("GET", "/api/config/export"),
    ("GET", "/api/gdrive/detect"),
    ("POST", "/api/keygen"),
    ("POST", "/api/decrypt"),
    ("POST", "/api/encrypt"),
    ("GET", "/api/cameras/discover"),
    ("POST", "/api/cameras/rtsp_url"),
    ("GET", "/api/usage_stats"),
    ("POST", "/api/usage_stats/consent"),
    ("GET", "/api/setup/state"),
    ("GET", "/api/setup/destinations"),
    ("POST", "/api/setup/choose"),
    ("POST", "/api/setup/reset"),
    ("GET", "/api/setup/dependencies"),
    ("POST", "/api/library/folder"),
    ("GET", "/api/library/videos"),
    ("GET", "/api/library/browse_folder"),
    ("GET", "/api/library/list_dirs"),
    ("GET", "/api/library/meta"),
    ("GET", "/api/library/thumb"),
    ("GET", "/api/library/file"),
    ("GET", "/api/library/boxes"),
    ("POST", "/api/library/compress"),
    ("POST", "/api/library/delete"),
    ("GET", "/api/library/trash"),
    ("GET", "/api/library/encrypted"),
    ("GET", "/api/library/enc_file"),
    ("POST", "/api/library/trash/restore"),
    ("POST", "/api/library/trash/purge"),
    ("POST", "/api/autocompress/start"),
    ("POST", "/api/autocompress/stop"),
    ("GET", "/api/autocompress/status"),
    ("POST", "/api/autocompress/scan_now"),
    ("GET", "/api/retention"),
    ("POST", "/api/retention/purge_now"),
    # M0.10: device tokens for the mobile client.
    ("GET", "/api/auth/tokens"),
    ("POST", "/api/auth/tokens"),
    ("DELETE", "/api/auth/tokens/abc123"),
    ("PATCH", "/api/auth/tokens/abc123"),
    ("POST", "/api/auth/tokens/revoke_all"),
    # M0.6: capabilities probe.
    ("GET", "/api/capabilities"),
    # M2.3: compression savings summary.
    ("GET", "/api/savings"),
    ("GET", "/api/live_metrics"),
    ("POST", "/api/analysis/start"),
    ("GET", "/api/analysis/<job_id>"),
    ("GET", "/api/analysis/<job_id>/export.<kind>"),
    # Demo branch: segment length plan for a file or live source.
    ("GET", "/api/segment-plan"),
    # Demo branch: Security cam settings and receiving state.
    ("GET", "/api/security-cam"),
    ("POST", "/api/security-cam"),
    # R5 5.4: natural-language search.
    ("GET", "/api/nl_search"),
    # R5 5.6/5.7: zones config + behavior events.
    ("GET", "/api/zones"),
    ("GET", "/api/events/recent"),
    # R6 Track B: chunked resumable upload.
    ("POST", "/api/upload/begin"),
    ("GET", "/api/upload/status"),
    ("POST", "/api/upload/chunk"),
    ("POST", "/api/upload/finish"),
    ("GET", "/api/upload/limit"),
    ("GET", "/api/upload/arrivals"),
    ("GET", "/api/upload/folder"),
    # R6 Track C: closed-app push settings.
    ("GET", "/api/push/config"),
    ("POST", "/api/push/test"),
    # Planner 6.9: a device registers its OWN push endpoint.
    ("GET", "/api/push/endpoint"),
    # Fall Week 3: zone-editor still, outbound webhook settings, update check.
    ("GET", "/api/zones/frame"),
    ("GET", "/api/webhook/config"),
    ("POST", "/api/webhook/test"),
    ("GET", "/api/setup/update_check"),
    # Fall 3.18: auto-update download + verify + install.
    ("GET", "/api/update/status"),
    ("POST", "/api/update/download"),
    ("POST", "/api/update/install"),
    # 2026-10-01: quiet-period timelapse summary generation.
    ("POST", "/api/timelapse"),
    # Search by picture (local CLIP model).
    ("GET", "/api/visual_search"),
    ("GET", "/api/visual_search/status"),
    ("POST", "/api/visual_search/setup"),
    ("POST", "/api/visual_search/index"),
    ("POST", "/api/visual_search/image"),
    ("GET", "/api/visual_search/thumb"),
    ("GET", "/api/deep_search"),
    ("GET", "/api/deep_search/status"),
    ("POST", "/api/deep_search/setup"),
    ("POST", "/api/deep_search/scan"),
    ("POST", "/api/deep_search/cancel"),
    ("POST", "/api/deep_search/forget"),
    ("POST", "/api/deep_search/auto"),
    ("GET", "/api/deep_search/thumb"),
    ("GET", "/api/labels"),
    ("POST", "/api/labels"),
    ("GET", "/api/labels/frame"),
    ("POST", "/api/labels/export"),
    ("GET", "/api/vehicles"),
    ("POST", "/api/vehicles/known"),
    ("DELETE", "/api/vehicles/known/ABC1234"),
    ("POST", "/api/vehicles/scan"),
]


@pytest.mark.parametrize("method,url", SAMPLES)
def test_url_resolves(method, url):
    """The URL binds to an endpoint for its method (no NotFound / 405)."""
    adapter = flask_app.url_map.bind("localhost")
    try:
        endpoint, _args = adapter.match(url, method=method)
    except RequestRedirect as exc:  # trailing-slash redirect still means it resolves
        endpoint = exc.new_url
    except (NotFound, MethodNotAllowed) as exc:  # pragma: no cover
        pytest.fail(f"{method} {url} did not resolve: {type(exc).__name__}")
    assert endpoint, f"{method} {url} resolved to an empty endpoint"


def test_sample_count_matches_route_count():
    """Every registered non-static route has a resolution sample here.

    73 through v2.2.0.dev0, then +4 for the M0.10 device-token routes and +1
    for the M0.6 capabilities probe. Note this counts url_map rules, so the GET
    and POST on /api/auth/tokens count twice; the sibling guard in
    test_gui_blueprint_registration.py keys on the rule STRING instead and so
    expects 77, not 78.
    """
    rules = [r for r in flask_app.url_map.iter_rules() if r.endpoint != "static"]
    # +1 for /api/nl_search (R5 5.4), +2 for /api/zones and /api/events/recent
    # (R5 5.6/5.7), +4 for the R6 chunked-upload routes, +2 for the R6
    # Track C push routes, +4 for the Fall Week 3 routes (zones/frame,
    # webhook config and test, setup/update_check), +3 for the Fall 3.18
    # auto-update routes (status, download, install), +1 for the 2026-10-01
    # /api/timelapse route (quiet-period summary generation), +1 for
    # /api/upload/limit (upload size cap, GET+POST on one rule), +1 for
    # /api/library/delete (move videos to the trash folder), +2 for the phone
    # upload routes (/api/upload/arrivals, /api/upload/folder), +5 for
    # /api/visual_search (status, setup, index, thumb),
    # +2 for /api/dev (output, open_logs), +3 for /api/analysis (start, status, export),
    # +2 for the plate model choice (GET and POST),
    # +1 for /api/live_metrics.
    assert len(SAMPLES) == len(rules) == 144
