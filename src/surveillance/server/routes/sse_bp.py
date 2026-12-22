"""
src/surveillance/server/routes/sse_bp.py

Live log stream over Server-Sent Events.
Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - blueprints).
"""

import json
import time

from flask import Blueprint, Response, request

from surveillance.server.state import _log_history, _log_lock

sse_bp = Blueprint("sse", __name__)

_POLL_S = 0.5
_KEEPALIVE_S = 15.0


@sse_bp.route("/api/logs")
def api_logs():
    """Server-Sent Events stream: delivers live log lines to the browser.

    Supports Last-Event-ID resume: on reconnect the browser sends the last
    event ID it received, and the server replays only newer entries so no
    lines are lost or duplicated across dropped connections.
    """
    last_event_id_hdr = request.headers.get("Last-Event-ID", "").strip()
    try:
        initial_last_sent = int(last_event_id_hdr) if last_event_id_hdr else 0
    except ValueError:
        initial_last_sent = 0

    def generate():
        last_sent = initial_last_sent

        # Every client reads the shared history itself. A single queue would
        # hand each line to only one of the open streams.
        idle_since = time.monotonic()
        while True:
            with _log_lock:
                fresh = [item for item in _log_history if item[0] > last_sent]
            for event_id, line in fresh:
                last_sent = event_id
                yield f"id: {event_id}\ndata: {json.dumps(line)}\n\n"
            if fresh:
                idle_since = time.monotonic()
            elif time.monotonic() - idle_since >= _KEEPALIVE_S:
                idle_since = time.monotonic()
                # Keepalive so the browser keeps the connection open.
                yield ": keepalive\n\n"
            time.sleep(_POLL_S)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",   # no Nginx buffering behind a proxy
        },
    )
