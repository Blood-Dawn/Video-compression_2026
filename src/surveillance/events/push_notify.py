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

import contextlib
import ipaddress
import json
import logging
import ntpath
import queue
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from surveillance.storage import paths as _paths
from surveillance.storage.private_json import write_private_json

log = logging.getLogger(__name__)

CONFIG_FILENAME = "push_config.json"

# Bounded so an event storm can never grow memory or slow the encode.
_MAX_QUEUE = 64
# Most events a single append_events call may publish before it summarises.
_MAX_PER_BATCH = 5
_POST_TIMEOUT_S = 3.0

# Serializes pin_resolution()'s process-wide socket.getaddrinfo monkeypatch
# (see its docstring) across this module and event_webhook, which reuses it.
_dns_pin_lock = threading.Lock()
_config_lock = threading.Lock()

DEFAULT_CONFIG = {
    "enabled": False,
    "topic_url": "",
    "token": "",
    "on_jobs": True,
    "on_events": True,
    "priority": "",          # "" = per-message default (events high, jobs normal)
}

_VALID_PRIORITIES = {"", "min", "low", "default", "high", "urgent"}

# Hostnames that only ever mean a cloud instance-metadata endpoint.
_BLOCKED_HOSTS = {
    "metadata", "metadata.google.internal", "metadata.goog",
    "instance-data", "instance-data.ec2.internal",
}

# Literals that sit INSIDE otherwise-allowed ranges and so need naming.
# 100.100.100.100 and 100.100.100.200 are Alibaba's metadata service inside
# CGNAT space; 192.0.0.192 is Oracle Cloud's (classic) metadata service;
# 168.63.129.16 is Azure's WireServer, reachable from every Azure VM;
# fd00:ec2::254 is the AWS IMDS IPv6 address inside unique-local space. None
# of these is ever a legitimate push or webhook receiver (planner 5.10).
_BLOCKED_IPS = {
    ipaddress.ip_address("100.100.100.100"),
    ipaddress.ip_address("100.100.100.200"),
    ipaddress.ip_address("192.0.0.192"),
    ipaddress.ip_address("168.63.129.16"),
    ipaddress.ip_address("fd00:ec2::254"),
}


# -- config -------------------------------------------------------------------


def config_path() -> Path:
    """Resolved lazily, not at import, so a test can point it somewhere safe.

    The suite patches THIS function rather than surveillance.storage.paths.state_file: a
    developer with push turned on must not have their own topic notified by
    a test run, and patching the shared paths module would reach further
    than this one file.
    """
    return _paths.state_file(CONFIG_FILENAME)


def load_config() -> dict:
    """The stored push config merged over the defaults. Never raises."""
    cfg = dict(DEFAULT_CONFIG)
    try:
        path = config_path()
        if not path.exists():
            return cfg
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return cfg
    except Exception:  # noqa: BLE001 - an unreadable config means "off"
        return cfg
    cfg["enabled"] = bool(data.get("enabled", False))
    cfg["topic_url"] = str(data.get("topic_url", "") or "").strip()
    cfg["token"] = str(data.get("token", "") or "").strip()
    cfg["on_jobs"] = bool(data.get("on_jobs", True))
    cfg["on_events"] = bool(data.get("on_events", True))
    prio = str(data.get("priority", "") or "").strip().lower()
    cfg["priority"] = prio if prio in _VALID_PRIORITIES else ""
    return cfg


def public_config(cfg: dict = None) -> dict:
    """The config as an API may echo it: the token becomes a boolean."""
    cfg = dict(cfg if cfg is not None else load_config())
    token = cfg.pop("token", "")
    cfg["has_token"] = bool(token)
    return cfg


def save_config(data: dict) -> "tuple[bool, str, dict]":
    """Validate and persist a config. Returns (ok, error, public_config).

    A topic URL is only required when the feature is being turned ON, so an
    operator can clear the switch without also clearing the URL they typed.
    ``token`` is left untouched when the caller omits the key entirely, which
    is how the dashboard re-saves the other fields without having to hold a
    secret it deliberately never received.
    """
    if not isinstance(data, dict):
        return False, "Request body must be a JSON object", public_config()
    for key in ("enabled", "on_jobs", "on_events"):
        # bool("false") is True, so a string would silently turn this on.
        if key in data and not isinstance(data[key], bool):
            return False, f"{key} must be true or false", public_config()
    current = load_config()
    enabled = data.get("enabled", current["enabled"])
    topic_url = str(data.get("topic_url", current["topic_url"]) or "").strip()
    on_jobs = data.get("on_jobs", current["on_jobs"])
    on_events = data.get("on_events", current["on_events"])
    prio = str(data.get("priority", current["priority"]) or "").strip().lower()
    if prio not in _VALID_PRIORITIES:
        return False, f"priority must be one of {sorted(_VALID_PRIORITIES - {''})}", public_config(current)
    if "token" in data:
        token = str(data.get("token") or "").strip()
    elif topic_url != current["topic_url"]:
        # The stored token belongs to the stored URL; never carry it to a new one.
        token = ""
    else:
        token = current["token"]

    if topic_url:
        ok, why = is_safe_push_url(topic_url)
        if not ok:
            return False, why, public_config(current)
    elif enabled:
        return False, "a topic URL is required to turn push on", public_config(current)

    cfg = {"enabled": enabled, "topic_url": topic_url, "token": token,
           "on_jobs": on_jobs, "on_events": on_events, "priority": prio}
    try:
        payload = dict(cfg)
        payload["saved_at"] = time.time()
        with _config_lock:
            write_private_json(config_path(), payload)
    except OSError as exc:
        return False, f"could not save push config: {exc}", public_config(current)
    return True, "", public_config(cfg)


# -- URL safety -----------------------------------------------------------------


def _addresses_for(host: str, label: str = "topic") -> "tuple[list, str]":
    """Every IP a host resolves to, or ([], reason). Literals skip DNS."""
    try:
        return [ipaddress.ip_address(host)], ""
    except ValueError:
        pass
    # Legacy IPv4 spellings (one decimal or hex integer, dotted hex or octal,
    # short forms such as 169.254.43518) are all 169.254.169.254 to a C
    # resolver. Judge them as the address they denote instead of leaving it
    # to whatever the platform's getaddrinfo happens to do with them.
    if all(c in "0123456789abcdefx." for c in host) and any(c.isdigit() for c in host):
        try:
            return [ipaddress.IPv4Address(socket.inet_aton(host))], ""
        except (OSError, ValueError):
            pass
    try:
        infos = socket.getaddrinfo(host, None)
    except (OSError, UnicodeError):
        return [], f"{label} host does not resolve"
    out = []
    for info in infos:
        try:
            out.append(ipaddress.ip_address(info[4][0]))
        except (ValueError, IndexError):
            continue
    if not out:
        return [], f"{label} host does not resolve"
    return out, ""


def _address_refused(ip) -> str:
    """Why this address may not be posted to, or "" if it is fine."""
    if getattr(ip, "ipv4_mapped", None):
        # ::ffff:169.254.169.254 must be judged as the v4 address it wraps.
        ip = ip.ipv4_mapped
    if ip in _BLOCKED_IPS:
        return "blocked cloud-metadata address"
    if ip.is_loopback:
        # Checked BEFORE the reserved test on purpose: Python counts ::1 as
        # reserved (it sits inside ::/8), and a loopback ntfy is the single
        # most common way to run this feature.
        return ""
    if ip.is_link_local:            # 169.254.0.0/16 and fe80::/10
        return "blocked link-local address"
    if ip.is_multicast:
        return "blocked multicast address"
    if ip.is_unspecified:
        return "blocked unspecified address"
    if ip.is_reserved:
        return "blocked reserved address"
    return ""


def _parse_checked(s: str, label: str, credential_field: str):
    """Shape checks on the raw text. Returns (reason, parsed); reason is "" when fine."""
    if not s:
        return f"empty {label} URL", None
    if len(s) > 2048:
        return f"{label} URL is too long", None
    try:
        parsed = urlparse(s)
    except ValueError:
        return f"{label} URL could not be parsed", None
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return f"scheme not allowed: {scheme or 'none'}", None
    if parsed.username or parsed.password:
        return f"credentials in the URL are not allowed, use the {credential_field}", None
    return "", parsed


def _host_of(parsed) -> "str | None":
    """Lowercase host, or None when it cannot be read."""
    try:
        # A trailing dot is the fully-qualified spelling of the same name
        # ("metadata.google.internal."), so it must not slip past the
        # hostname blocklist.
        return (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        return None


def _check_url(url, *, require_path: bool, label: str,
               credential_field: str) -> "tuple[bool, str, list, str]":
    """The one SSRF check behind every public guard. Returns (ok, reason, addrs, host)."""
    why, parsed = _parse_checked(str(url or "").strip(), label, credential_field)
    if why:
        return False, why, [], ""
    host = _host_of(parsed)
    if host is None:
        return False, f"{label} URL host could not be parsed", [], ""
    if not host:
        return False, f"no host in the {label} URL", [], ""
    if host in _BLOCKED_HOSTS:
        return False, "blocked cloud-metadata host", [], host
    if require_path and not (parsed.path or "").strip("/"):
        return False, "no topic in the URL path, for example http://192.168.1.50:8080/svcs-alerts", [], host
    addrs, why = _addresses_for(host, label)
    if why:
        return False, why, [], host
    for ip in addrs:
        refused = _address_refused(ip)
        if refused:
            return False, refused, [], host
    return True, "", addrs, host


def validate_push_url(url) -> "tuple[bool, str, list, str]":
    """Validate an ntfy topic URL. Returns (ok, reason, addrs, host).

    Allows http and https to loopback, RFC1918 / unique-local, and public
    hosts, because a self-hosted ntfy is legitimately any of those. Refuses
    other schemes, URL-embedded credentials, a missing topic path, the
    cloud-metadata hostnames and addresses, and anything whose DNS answer
    lands on a refused address. A trailing dot on the hostname is stripped
    before any of these checks, so the fully-qualified spelling of a blocked
    name cannot slip past the blocklist.

    ``addrs`` and ``host`` are the exact addresses this call resolved and
    approved, and the hostname they belong to. A caller that goes on to
    make the real request MUST reuse them (see ``pin_resolution`` below)
    rather than resolving the hostname a second time: two independent
    lookups is the SEC-017 DNS-rebinding gap, where a hostile DNS answer
    can differ between the check and the connection.
    """
    return _check_url(url, require_path=True, label="topic",
                      credential_field="token field")


def is_safe_push_url(url) -> "tuple[bool, str]":
    """Validate an ntfy topic URL. Returns (ok, reason).

    A caller that is about to make the actual request should call
    ``validate_push_url`` instead and pin the connection to the addresses it
    returns (see ``pin_resolution``).
    """
    ok, why, _addrs, _host = validate_push_url(url)
    return ok, why


def check_outbound_url(url, *, require_path: bool, label: str,
                        credential_field: str) -> "tuple[bool, str]":
    """A shared, label-aware (ok, reason) SSRF guard for one-off checks.

    ``validate_push_url``/``pin_resolution`` above are the pinned, DNS-
    rebinding-safe guard for a URL this module is about to POST to itself,
    and remain the only path used for that. This function is for a caller
    that needs the SAME blocklist and address checks but is not making the
    request yet and so has nothing to pin a connection to: a device
    registering its own push endpoint (planner 6.9). The URL is checked at
    registration time; whatever later posts to it must pin its own resolution.

    ``label`` names the feature in messages ("push endpoint", "webhook") and
    ``credential_field`` names the form field that holds a secret instead,
    so each caller's operator is told about a field that actually exists on
    their form. ``require_path`` additionally refuses a bare host, which
    matters for an ntfy-style topic URL and not for others.
    """
    ok, why, _addrs, _host = _check_url(url, require_path=require_path, label=label,
                                        credential_field=credential_field)
    return ok, why


@contextlib.contextmanager
def pin_resolution(host: str, addrs: list):
    """Force every DNS lookup for ``host`` to return exactly ``addrs``.

    SEC-017: ``validate_push_url`` resolves the topic host once to decide
    whether it is safe. Without this, the HTTP client that makes the real
    request resolves the SAME hostname a second time, independently, and a
    hostile authoritative DNS server can answer those two lookups
    differently (a public address for the validation lookup, a loopback or
    link-local address for the connection) and walk straight through the
    guard. Pinning ``socket.getaddrinfo`` for the lifetime of one request
    means there is only ever one resolution in effect: whatever DNS
    actually answers with at connect time is ignored for this host, and
    only the already-validated addresses are used. TLS verification is
    unaffected, since the hostname passed to the HTTP client (and used for
    SNI / certificate matching) never changes, only which address it
    connects the socket to.

    Serialized with a module-level lock: this monkeypatches
    ``socket.getaddrinfo`` process-wide for the duration, so concurrent
    calls (from this module and from ``event_webhook``, which reuses this
    same guard) must not overlap.
    """
    normalized_host = (host or "").lower().rstrip(".")
    pinned = []
    for ip in addrs:
        family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
        pinned.append((family, str(ip)))

    original_getaddrinfo = None

    def _pinned_getaddrinfo(node, port, family=0, type=0, proto=0, flags=0):
        # A trailing dot is the same name, and urllib keeps it when connecting.
        if (node or "").lower().rstrip(".") != normalized_host:
            return original_getaddrinfo(node, port, family, type, proto, flags)
        try:
            port_num = int(port) if port not in (None, "") else 0
        except (TypeError, ValueError):
            port_num = 0
        result = []
        for fam, ip_str in pinned:
            if family and family != fam:
                continue
            sockaddr = (ip_str, port_num) if fam == socket.AF_INET else (ip_str, port_num, 0, 0)
            result.append((fam, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr))
        if not result:
            # Nothing pinned matches the requested family. Fail closed with
            # a normal resolution error rather than silently falling back
            # to a fresh, unpinned lookup that would reopen the gap.
            raise socket.gaierror(f"no pinned address for {node!r} matching the requested family")
        return result

    with _dns_pin_lock:
        # Read the original under the lock, or an overlapping pin captures
        # the other pin's wrapper and restores it for the rest of the run.
        original_getaddrinfo = socket.getaddrinfo
        socket.getaddrinfo = _pinned_getaddrinfo
        try:
            yield
        finally:
            socket.getaddrinfo = original_getaddrinfo


# -- posting --------------------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A 3xx becomes an error instead of a second, unvalidated request."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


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


# -- the fire-and-forget worker ---------------------------------------------------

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


# -- message shaping --------------------------------------------------------------


def _event_message(ev: dict) -> "tuple[str, str, str]":
    """(title, message, tags) for one behavior event."""
    kind = str(ev.get("kind") or "event")
    label = str(ev.get("label") or "").strip() or "object"
    cam = str(ev.get("camera_id") or "").strip()
    gid = str(ev.get("geometry_id") or "").strip()
    where = f" on {cam}" if cam else ""
    if kind == "line_crossing":
        direction = str(ev.get("direction") or "").strip()
        heading = f" heading {direction}" if direction else ""
        at = f" at {gid}" if gid else ""
        return ("SVCS: line crossed",
                f"A {label} crossed{at}{heading}{where}.", "rotating_light")
    if kind == "loitering":
        dwell = ev.get("dwell_s")
        for_s = f" for {int(float(dwell))}s" if dwell is not None else ""
        at = f" in {gid}" if gid else ""
        return ("SVCS: loitering",
                f"A {label} is loitering{at}{for_s}{where}.", "eyes")
    return ("SVCS: " + kind.replace("_", " "),
            f"A {label} raised {kind.replace('_', ' ')}{where}.", "bell")


def _human_bytes(n: int) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TB"


# A Windows drive or UNC path with any depth, or a POSIX path with at least
# two segments (so "and/or" in prose is left alone).
_SEG = r"[^\s\\/:*?\"<>|]"
_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|\\\\)(?:" + _SEG + r"+[\\/])*" + _SEG + r"*"
    r"|/(?:" + _SEG + r"+/)+" + _SEG + r"*")


def strip_paths(text: str) -> str:
    """Replace every file path in text with its last segment."""
    return _PATH_RE.sub(lambda m: ntpath.basename(m.group(0).rstrip("\\/")), text)


def _job_message(entry: dict) -> "tuple[str, str, str]":
    """(title, message, tags) for one finished job."""
    status = str(entry.get("status") or "completed").lower()
    # Labels are often folder paths and errors often quote FFmpeg's paths;
    # only the last segment leaves the machine.
    label = strip_paths(str(entry.get("label") or "").strip()) or "a run"
    elapsed = entry.get("elapsed_s")
    took = f" in {elapsed}s" if elapsed else ""
    if status == "error":
        err = strip_paths(str(entry.get("error") or "").strip())
        detail = f": {err}" if err else ""
        return ("SVCS: compression failed", f"{label} failed{took}{detail}", "x")
    if str(entry.get("kind") or "") == "cap":
        return ("SVCS: storage cap reached", label, "warning")
    if status == "stopped":
        return ("SVCS: compression stopped", f"{label} was stopped{took}.", "warning")
    bin_, bout = int(entry.get("bytes_in") or 0), int(entry.get("bytes_out") or 0)
    saved = ""
    if bin_ > 0 and bout > 0:
        pct = max(0.0, (1.0 - (bout / bin_)) * 100.0)
        saved = f", {_human_bytes(bin_)} to {_human_bytes(bout)}, {pct:.0f} percent saved"
    return ("SVCS: compression finished", f"{label} finished{took}{saved}.",
            "white_check_mark")


# -- the two publish entry points --------------------------------------------------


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
