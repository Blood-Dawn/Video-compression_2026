"""
src/surveillance/telemetry/redact.py

One place that strips camera passwords out of URLs in any text: log lines,
exception messages, job history and API responses.

RTSP camera URLs carry user:password@ inline, and camera passwords often
contain '@' or '/', which a standard URL parser or a "stop at the first @"
regex gets wrong (the leftover part of the password survives). This scrubber
takes everything from "scheme://" up to the LAST '@' before whitespace as the
userinfo. When a path or query also holds an '@' it removes more than it
strictly has to, which is the safe direction.

Lives in utils so the pipeline can use it without importing the GUI package.

Author: Bloodawn (KheivenD), 2026-12-19 (cleanup review S01-003, S10-059,
S11-031, S17-049).
"""

from __future__ import annotations

import re

_URL_USERINFO_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)(\S*)@")


def scrub_url_credentials(text, keep_username: bool = True) -> str:
    """Return ``text`` with the password of every URL in it replaced by ***.

    keep_username=True keeps "user:" so an operator can tell cameras apart,
    and leaves a URL that has a username but no password alone.
    keep_username=False replaces the whole userinfo with "***".
    """
    if text is None:
        return ""
    s = str(text)
    if "@" not in s:
        return s

    def _repl(m: re.Match) -> str:
        scheme, userinfo = m.group(1), m.group(2)
        if keep_username:
            if ":" not in userinfo:
                return m.group(0)
            user = userinfo.split(":", 1)[0]
            if user and "/" not in user:
                return f"{scheme}{user}:***@"
        return f"{scheme}***@"

    return _URL_USERINFO_RE.sub(_repl, s)
