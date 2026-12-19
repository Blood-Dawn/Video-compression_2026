"""
utils.crash_reporting  -  Opt-in Sentry initialization.

Crash reporting is opt-in for two reasons: privacy, and not wanting the
casual / open-source install to phone home to our infra by default. The
flow:

1. The user (or our own internal build) installs sentry-sdk via
   ``uv sync --extra crash-reporting``. Without the SDK, this module
   is a no-op - every public function returns immediately.

2. The runtime checks two environment variables, both of which must
   be set for any traces to leave the machine:

       SVCS_ENABLE_SENTRY=1
       SENTRY_DSN=https://<key>@o<org>.ingest.sentry.io/<project>

3. PII scrubbing is enabled hard-coded - we don't ship request headers,
   cookies, or user IPs. Every event and breadcrumb also passes through
   ``scrub_event``, which removes camera credentials from URLs and
   replaces the home folder with "~" in all text, because exception
   messages and log lines can carry both.

To test locally without sending to real Sentry, you can use any DSN with
a fake key - the SDK still produces a structured event you can see in
logs, and it'll drop the network call cleanly when the DSN doesn't
resolve.

This module exposes only ``init_crash_reporting()`` and
``capture_exception()``; callers should NOT import sentry_sdk directly,
so that the rest of the codebase stays clean when the SDK is absent.

Author: Bloodawn (KheivenD), 2026-05-14 (audit item: crash reporting).
"""

from __future__ import annotations

import logging
import os

_log = logging.getLogger(__name__)

# Set on a successful init so capture_exception() knows whether to
# bother. We don't import sentry_sdk at module top: that would crash
# the casual install where the SDK is intentionally absent.
_SENTRY_ENABLED: bool = False


def _is_truthy_env(name: str) -> bool:
    """Return True if env var ``name`` is set to a truthy value."""
    value = os.environ.get(name, "").strip().lower()
    return value in ("1", "true", "yes", "on")


def _scrub_text(text: str) -> str:
    try:
        from utils.redact import scrub_url_credentials
    except ModuleNotFoundError:  # pragma: no cover - import path shim
        from src.utils.redact import scrub_url_credentials
    out = scrub_url_credentials(text, keep_username=False)
    home = os.path.expanduser("~")
    if home and home not in ("~", "/") and home in out:
        out = out.replace(home, "~")
    return out


def scrub_event(event, _hint=None):
    """Return ``event`` with every string scrubbed (Sentry before_send hook).

    Walks dicts, lists and tuples, so messages, exception values, log
    breadcrumbs and frame file paths are all covered.
    """
    if isinstance(event, str):
        return _scrub_text(event)
    if isinstance(event, dict):
        return {k: scrub_event(v) for k, v in event.items()}
    if isinstance(event, list):
        return [scrub_event(v) for v in event]
    if isinstance(event, tuple):
        return tuple(scrub_event(v) for v in event)
    return event


def init_crash_reporting(
    release: str | None = None,
    environment: str | None = None,
) -> bool:
    """Initialize Sentry if the SDK is installed and opt-in is on.

    Args:
        release: Build/version identifier shown in Sentry events. We
            pass the SVCS package version when called from run_gui.
        environment: 'dev' | 'beta' | 'production'. Helps split traffic
            in the Sentry UI. Defaults to 'dev' for source runs and
            'production' for frozen exe runs.

    Returns:
        True if Sentry was wired up; False if it was skipped (SDK not
        installed, env vars not set, or DSN missing).
    """
    global _SENTRY_ENABLED

    if _SENTRY_ENABLED:
        return True  # already wired, idempotent

    if not _is_truthy_env("SVCS_ENABLE_SENTRY"):
        # Opt-in flag isn't set; never phone home.
        return False

    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        _log.info(
            "crash_reporting: SVCS_ENABLE_SENTRY=1 but SENTRY_DSN is empty; "
            "skipping init."
        )
        return False

    try:
        import sentry_sdk  # local import: only loaded when opt-in is on
    except ImportError:
        _log.info(
            "crash_reporting: sentry-sdk not installed. Install with "
            "`uv sync --extra crash-reporting` to enable."
        )
        return False

    # Auto-detect environment if caller didn't pass one. Frozen exe ==
    # production by default; source runs are dev unless overridden.
    if environment is None:
        environment = "production" if _is_truthy_env("SVCS_FROZEN") else "dev"

    try:
        sentry_sdk.init(
            dsn=dsn,
            release=release,
            environment=environment,
            # PII off by default. The SDK still strips most of it, but
            # being explicit here means a future SDK update can't quietly
            # flip the default and start exfiltrating headers/cookies.
            send_default_pii=False,
            # Performance traces sample rate. 0 = errors only, no
            # performance data. We can crank this up later if we want
            # to track encoder hot paths.
            traces_sample_rate=0.0,
            # Don't auto-attach local variables to frames - they may
            # contain file paths or video filenames the user considers
            # sensitive.
            include_local_variables=False,
            # Exception messages and log lines can hold an RTSP URL with the
            # camera password, or the user's home path.
            before_send=scrub_event,
            before_breadcrumb=scrub_event,
        )
    except Exception as exc:  # noqa: BLE001  - never let init crash startup
        _log.warning("crash_reporting: sentry init failed: %s", exc)
        return False

    _SENTRY_ENABLED = True
    _log.info(
        "crash_reporting: Sentry enabled (release=%s, env=%s).",
        release, environment,
    )
    return True


def capture_exception(exc: BaseException) -> None:
    """Forward an exception to Sentry if init succeeded; otherwise no-op.

    Use this from explicit try/except blocks where you want to record
    the error but not crash the surrounding flow (e.g. inside a Flask
    route handler that returns 500 to the user). Unhandled exceptions
    are picked up automatically by Sentry's signal handlers - you do
    NOT need to call this for those.
    """
    if not _SENTRY_ENABLED:
        return
    try:
        import sentry_sdk
        sentry_sdk.capture_exception(exc)
    except Exception:  # noqa: BLE001 - reporting must not raise
        pass


def is_enabled() -> bool:
    """Return True if Sentry was successfully initialized this process."""
    return _SENTRY_ENABLED
