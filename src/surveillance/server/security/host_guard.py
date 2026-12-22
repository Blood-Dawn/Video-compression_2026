"""
src/surveillance/server/security/host_guard.py

Host header allow-list against DNS rebinding (S06-009).

The CSRF guard compares Origin with Host, and the desktop app serves an open
dashboard on 127.0.0.1. A hostile page on attacker.example can point its DNS
name at 127.0.0.1 after the page loads; the browser then sends Origin and Host
both set to attacker.example, so the CSRF check passes and the page can read
and drive the dashboard. Refusing Host names the server does not know closes
that hole.

Accepted hosts:
  * any IP literal (rebinding needs a DNS name the attacker controls)
  * localhost and *.localhost
  * this machine's name, its .local mDNS form and its FQDN, which are also the
    names the TLS certificate is issued for
  * names listed in SVCS_ALLOWED_HOSTS (comma separated), for a reverse proxy
    or a custom DNS name; "*" turns the check off

Author: Bloodawn (KheivenD), 2026-12-19 (cleanup review S06-009).
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from functools import lru_cache

from flask import Flask, Response, request

ENV_ALLOWED_HOSTS = "SVCS_ALLOWED_HOSTS"


_HOST_RE = re.compile(r"^(\[[0-9a-f:.]+\]|[a-z0-9._-]+)(:\d{1,5})?$")


def _hostname_of(host_header: str) -> str:
    """The bare host of a Host header, or "" when the header is malformed.

    Strict on purpose: userinfo, spaces or trailing text are refused rather
    than guessed at, so an odd header never reads as an IP literal.
    """
    m = _HOST_RE.match((host_header or "").strip().lower())
    if not m:
        return ""
    return m.group(1).strip("[]").rstrip(".")


@lru_cache(maxsize=1)
def _machine_names() -> frozenset[str]:
    names = set()
    for fn in (socket.gethostname, socket.getfqdn):
        try:
            n = (fn() or "").strip().lower().rstrip(".")
        except OSError:
            continue
        if n:
            names.add(n)
            names.add(n.split(".", 1)[0] + ".local")
    return frozenset(names)


def _env_names(env=None) -> set[str]:
    env = os.environ if env is None else env
    raw = env.get(ENV_ALLOWED_HOSTS, "")
    return {n.strip().lower().rstrip(".") for n in raw.split(",") if n.strip()}


def is_allowed_host(host_header: str, env=None) -> bool:
    """True if a request with this Host header may reach the dashboard."""
    extra = _env_names(env)
    if "*" in extra:
        return True
    h = _hostname_of(host_header)
    if not h:
        return False
    try:
        ipaddress.ip_address(h)
        return True
    except ValueError:
        pass
    if h == "localhost" or h.endswith(".localhost"):
        return True
    return h in _machine_names() or h in extra


def install_host_guard(app: Flask) -> None:
    """Refuse requests whose Host header is not a name this server answers to."""

    @app.before_request
    def _host_guard():
        if is_allowed_host(request.host):
            return None
        return Response(
            "Unknown host name. If you reach Surveillance through a custom name, "
            f"add it to {ENV_ALLOWED_HOSTS}.", 400)
