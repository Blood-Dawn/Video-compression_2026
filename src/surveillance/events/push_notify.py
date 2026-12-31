"""
src/surveillance/events/push_notify.py - closed-app push to a self-hosted ntfy topic
(R6 TRACK C1).

The M5 phone notifications only fire while the app process is alive. This
module closes that gap without handing anything to a third-party push
service: the SERVER posts a short message to an ntfy topic the operator
hosts, and the phone's ntfy client (or any UnifiedPush distributor) wakes up
and shows it even when SVCS itself is fully closed.

Rules this module keeps:

* OFF by default. An empty topic URL makes every publish call a no-op, so a
  stock install never opens a socket it was not asked to open.
* No third-party default. Nothing is baked in; the operator types their own
  URL or no push happens at all.
* SSRF-aware but LAN-friendly. A self-hosted ntfy normally lives on
  127.0.0.1 or a 192.168.x.x box, so the pipeline's input-source guard
  (SEC-013) is exactly backwards here: loopback and RFC1918 are the
  LEGITIMATE targets. What stays refused is the cloud-metadata surface
  (link-local 169.254.0.0/16 and fe80::/10, the Alibaba 100.100.100.100/
  100.100.100.200 literals, the Oracle Cloud 192.0.0.192 literal, the Azure
  WireServer 168.63.129.16 literal, the AWS IPv6 IMDS address, the
  metadata.* hostnames), every scheme that is not http or https, and
  credentials smuggled into the URL. Redirects are never followed, so a
  permitted host cannot bounce the request onto a refused one, and hostnames
  are checked AFTER resolution so a friendly name pointing at
  169.254.169.254 is refused too. A trailing dot on the hostname (the
  fully-qualified spelling of the same name) is stripped before that check,
  so it cannot be used to slip past the blocklist.
* Never blocks a run. Publishing happens on one daemon worker behind a
  bounded queue; a full queue drops the message rather than slowing the
  encode that raised it. An ntfy server that is down costs a log line.
* No secrets in the payload. Titles and bodies carry the event kind, camera
  id, and class label only, the same fields events.jsonl already holds.
  Plate text, file paths, and stream credentials never reach it. Header
  values are stripped of control characters so a crafted label cannot
  inject a header.

Config lives in its own state file rather than gui_state.json, because it
may hold an ntfy access token and gui_state.json's contract is "paths, no
secrets". The file is written 0o600 the same way device_tokens.json is.

``check_outbound_url`` exposes the same guard, with caller-specific wording,
for URLs this module does not post to itself (a device's own push endpoint).

Author: Bloodawn (KheivenD), 2026-08-17 (R6 TRACK C1).
"""

from __future__ import annotations

import logging
import queue
import threading
import time
import urllib.error
import urllib.request

from surveillance.events.outbound_url import (  # noqa: F401 (re-exported)
    _dns_pin_lock,
    _BLOCKED_HOSTS,
    _BLOCKED_IPS,
    _addresses_for,
    _address_refused,
    _parse_checked,
    _host_of,
    _check_url,
    validate_push_url,
    is_safe_push_url,
    check_outbound_url,
    pin_resolution,
    _NoRedirect,
)
from surveillance.events.push_config import (  # noqa: F401 (re-exported)
    CONFIG_FILENAME,
    _config_lock,
    DEFAULT_CONFIG,
    _VALID_PRIORITIES,
    config_path,
    load_config,
    public_config,
    save_config,
)
from surveillance.events.push_messages import (  # noqa: F401 (re-exported)
    _event_message,
    _human_bytes,
    _SEG,
    _PATH_RE,
    strip_paths,
    _job_message,
)

log = logging.getLogger(__name__)


# Bounded so an event storm can never grow memory or slow the encode.
_MAX_QUEUE = 64
# Most events a single append_events call may publish before it summarises.
_MAX_PER_BATCH = 5
_POST_TIMEOUT_S = 3.0


def _header_safe(value: str, limit: int = 200) -> str:
    """Header-safe text: no control characters, latin-1 clean, bounded.

    ntfy carries the title, tags, and priority as HTTP HEADERS, so a newline
    in a class label or camera id would be a header-injection primitive.
    """
    out = []
    for ch in str(value or ""):
        code = ord(ch)
        if code < 32 or code == 127:
            continue
        out.append(ch if code < 127 else "?")
    return "".join(out)[:limit].strip()


def _post(cfg: dict, title: str, message: str, tags: str = "",
          priority: str = "", timeout: float = _POST_TIMEOUT_S) -> "tuple[bool, str]":
    """One synchronous POST to the configured topic. Returns (ok, detail)."""
    url = cfg.get("topic_url", "")
    ok, why, addrs, host = validate_push_url(url)
    if not ok:
        return False, why
    body = str(message or "").encode("utf-8")[:4096]
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "text/plain; charset=utf-8")
    req.add_header("User-Agent", "SVCS")
    if title:
        req.add_header("Title", _header_safe(title))
    if tags:
        req.add_header("Tags", _header_safe(tags, 120))
    effective = cfg.get("priority") or priority
    if effective:
        req.add_header("Priority", _header_safe(effective, 16))
    token = cfg.get("token") or ""
    if token:
        req.add_header("Authorization", "Bearer " + _header_safe(token, 512))
    # An empty ProxyHandler: an HTTP(S)_PROXY from the environment would send the
    # request to the proxy, which resolves the host itself and skips the pin.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    try:
        with pin_resolution(host, addrs):
            with opener.open(req, timeout=timeout) as resp:
                code = getattr(resp, "status", None) or resp.getcode()
        return (200 <= int(code) < 300), f"HTTP {code}"
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            return False, f"HTTP {exc.code} redirect refused"
        return False, f"HTTP {exc.code}"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return False, f"could not reach the topic: {exc}"


_queue: "queue.Queue" = queue.Queue(maxsize=_MAX_QUEUE)
_worker_lock = threading.Lock()
_worker_started = False
_inflight_lock = threading.Lock()
_inflight = 0


def _adjust_inflight(delta: int) -> None:
    global _inflight
    with _inflight_lock:
        _inflight += delta


def _worker_loop() -> None:
    while True:
        item = _queue.get()
        try:
            cfg, title, message, tags, priority = item
            ok, detail = _post(cfg, title, message, tags, priority)
            if not ok:
                log.warning("Push not delivered: %s", detail)
        except Exception as exc:  # noqa: BLE001 - a publish must never die loudly
            log.warning("Push worker error: %s", exc)
        finally:
            _adjust_inflight(-1)
            _queue.task_done()


def _ensure_worker() -> None:
    global _worker_started
    with _worker_lock:
        if _worker_started:
            return
        threading.Thread(target=_worker_loop, name="svcs-push",
                         daemon=True).start()
        _worker_started = True


def flush(timeout: float = 3.0) -> bool:
    """Wait for queued pushes to finish. Test helper; returns True if drained."""
    deadline = time.time() + max(0.0, float(timeout))
    while time.time() < deadline:
        with _inflight_lock:
            if _inflight == 0 and _queue.empty():
                return True
        time.sleep(0.01)
    with _inflight_lock:
        return _inflight == 0 and _queue.empty()


def publish(title: str, message: str, tags: str = "", priority: str = "",
            cfg: dict = None) -> bool:
    """Queue one push. False when disabled, unconfigured, or the queue is full."""
    cfg = cfg if cfg is not None else load_config()
    if not cfg.get("enabled") or not cfg.get("topic_url"):
        return False
    _ensure_worker()
    try:
        _adjust_inflight(1)
        _queue.put_nowait((dict(cfg), title, message, tags, priority))
        return True
    except queue.Full:
        _adjust_inflight(-1)
        log.warning("Push queue full, dropped: %s", title)
        return False


def send_test(topic_url: str = None, token: str = None) -> "tuple[bool, str]":
    """Post a test message synchronously so a UI button can report the truth.

    Accepts an UNSAVED topic URL so an operator can prove a URL reaches their
    ntfy before committing it, which is the order people actually work in.
    """
    cfg = load_config()
    if topic_url is not None:
        cfg = dict(cfg)
        saved_url = str(cfg.get("topic_url") or "").strip()
        cfg["topic_url"] = str(topic_url or "").strip()
        if token is not None:
            cfg["token"] = str(token or "").strip()
        elif cfg["topic_url"] != saved_url:
            # The saved token is never shown to the dashboard, so it must not
            # be sent to a URL that was never saved either: that would let a
            # test button read it back from a server the caller controls.
            cfg["token"] = ""
    if not cfg.get("topic_url"):
        return False, "no topic URL is configured"
    return _post(cfg, "SVCS test", "Push is wired up. This is a test message "
                 "from your SVCS server.", tags="white_check_mark")


def publish_events(events: list, camera_id: str = "") -> int:
    """Push behavior events. Returns how many messages were queued.

    Best effort in every direction: disabled config, a bad URL, or a full
    queue all return quietly. The caller is the encode loop and must never
    learn that a notification failed.
    """
    if not events:
        return 0
    try:
        cfg = load_config()
        if not cfg.get("enabled") or not cfg.get("on_events"):
            return 0
        sent = 0
        for ev in list(events)[:_MAX_PER_BATCH]:
            if not isinstance(ev, dict):
                continue
            payload = dict(ev)
            payload.setdefault("camera_id", camera_id)
            title, message, tags = _event_message(payload)
            if publish(title, message, tags, priority="high", cfg=cfg):
                sent += 1
        extra = len(events) - _MAX_PER_BATCH
        if extra > 0:
            publish("SVCS: more events",
                    f"{extra} further event(s) were recorded in the same batch.",
                    "bell", priority="default", cfg=cfg)
        return sent
    except Exception as exc:  # noqa: BLE001
        log.debug("Event push skipped: %s", exc)
        return 0


def publish_job(entry: dict) -> bool:
    """Push one finished job entry. Best effort, never raises."""
    if not isinstance(entry, dict):
        return False
    try:
        cfg = load_config()
        if not cfg.get("enabled") or not cfg.get("on_jobs"):
            return False
        title, message, tags = _job_message(entry)
        return publish(title, message, tags, priority="default", cfg=cfg)
    except Exception as exc:  # noqa: BLE001
        log.debug("Job push skipped: %s", exc)
        return False
