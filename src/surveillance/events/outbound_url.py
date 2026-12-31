"""Which outbound URLs the server may call (SSRF guard), shared by push and webhooks.

One reason to change: the network safety rules.
"""

from __future__ import annotations

import contextlib
import ipaddress
import socket
import threading
import urllib.error
import urllib.request
from urllib.parse import urlparse


# Serializes pin_resolution()'s process-wide socket.getaddrinfo monkeypatch
# (see its docstring) across this module and event_webhook, which reuses it.
_dns_pin_lock = threading.Lock()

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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A 3xx becomes an error instead of a second, unvalidated request."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None
