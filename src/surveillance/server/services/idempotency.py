"""
Idempotency keys for requests that start work or move files.

A client sends ``Idempotency-Key: <random id>`` with a POST. The first request
with that key runs; a repeat (double click, or a retry after a dropped
connection) gets the saved answer back instead of running again. A repeat that
arrives while the first is still running gets 409.

This is a decorator, not a before_request hook, on purpose: it runs after every
before_request hook (host guard, CSRF, Basic-Auth) and sits under
``password_only``, so a saved answer is never handed to a caller who has not
passed the same checks.

Only successful (2xx) answers are saved, so a failed request can be retried
with the same key. Requests without the header behave exactly as before.

Author: Bloodawn (KheivenD), 2026-12-26.
"""

from __future__ import annotations

import functools
import hashlib
import re
import threading
import time
from collections import OrderedDict

from flask import Response, jsonify, make_response, request

HEADER = "Idempotency-Key"
_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
_TTL_S = 600
_MAX_ENTRIES = 256

_lock = threading.Lock()
# cache key -> (expires_at, body_hash, response tuple or None while running)
_seen: "OrderedDict[tuple, tuple]" = OrderedDict()


def reset() -> None:
    """Forget every saved answer (tests)."""
    with _lock:
        _seen.clear()


def _prune(now: float) -> None:
    for k in [k for k, v in _seen.items() if v[0] <= now and v[2] is not None]:
        del _seen[k]
    while len(_seen) > _MAX_ENTRIES:
        _seen.popitem(last=False)


def idempotent(view):
    """Run ``view`` at most once per Idempotency-Key."""

    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        key = request.headers.get(HEADER, "")
        if not _KEY_RE.match(key):
            return view(*args, **kwargs)
        who = hashlib.sha256(
            request.headers.get("Authorization", "").encode()).hexdigest()
        cache_key = (request.path, who, key)
        body_hash = hashlib.sha256(request.get_data(cache=True)).hexdigest()
        now = time.monotonic()
        with _lock:
            _prune(now)
            hit = _seen.get(cache_key)
            if hit is None:
                _seen[cache_key] = (now + _TTL_S, body_hash, None)
        if hit is not None:
            _, first_hash, saved = hit
            if first_hash != body_hash:
                return jsonify({"error": "This Idempotency-Key was used for a different request."}), 422
            if saved is None:
                return jsonify({"error": "The same request is still running."}), 409
            data, status, mimetype = saved
            resp = Response(data, status=status, mimetype=mimetype)
            resp.headers["Idempotent-Replay"] = "true"
            return resp
        done = False
        try:
            resp = make_response(view(*args, **kwargs))
            if 200 <= resp.status_code < 300:
                with _lock:
                    _seen[cache_key] = (now + _TTL_S, body_hash,
                                        (resp.get_data(), resp.status_code, resp.mimetype))
                done = True
            return resp
        finally:
            if not done:
                with _lock:
                    _seen.pop(cache_key, None)

    return wrapper
