#!/usr/bin/env python3
"""
run_gui.py  -  Launch the SVCS web dashboard.

Usage:
    python run_gui.py              # Windows: opens the SVCS window
    python run_gui.py --browser    # open in the web browser instead
    python run_gui.py --no-browser # server only, no window (Docker, tests)
    python run_gui.py --port 8080  # custom port
    python run_gui.py --host 0.0.0.0 --port 5000  # accessible over LAN

On Windows the dashboard opens in its own window (see
surveillance/server/desktop.py); elsewhere it opens in your browser at
http://localhost:5000.
Drop your test videos into the data/ folder and click the ⟳ button
to find them automatically.

On first start (or whenever pyproject.toml has changed), this script
runs ``uv sync --extra enhance`` to install the Real-ESRGAN
super-resolution stack. Object detection (YOLOv8n on ONNX Runtime) is
already in the core deps; no extra needed.

The plate reader is optional and is NOT installed through an extra: the
``plates`` extra (EasyOCR) replaces opencv-contrib-python with a headless
build and breaks background subtraction. Use scripts/dev/install_plates.ps1,
which installs the ONNX plate reader into the same environment safely
(see the [plates] note in pyproject.toml).

If ``uv`` isn't on PATH or the install fails, the dashboard still
launches - relevant features just degrade gracefully (Real-ESRGAN
falls back to bicubic, the plate reader hides its UI when no backend is
installed).

Pass ``--no-sync`` to skip the dependency check entirely.

Author: Bloodawn (KheivenD)
"""

import argparse
import functools
import hashlib
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from threading import Timer

# Make src/ importable regardless of working directory
sys.path.insert(0, str(Path(__file__).parent / "src"))

# Note: do NOT import surveillance.server.app at module load time. We want the optional
# `enhance` extra installed first (see _ensure_extras_installed
# below) so that surveillance.server.app's lazy imports of realesrgan find it
# on the first request after a fresh clone.
# Author: Bloodawn (KheivenD), 2026-05-03.

_REPO_ROOT = Path(__file__).parent
_PYPROJECT = _REPO_ROOT / "pyproject.toml"
_UV_LOCK   = _REPO_ROOT / "uv.lock"

# The uv sync stamp tracks whether pyproject.toml + uv.lock have changed
# since the last successful auto-install. It lives in the platform cache
# dir (e.g. %LOCALAPPDATA%\SVCS on Windows, ~/Library/Caches/SVCS on
# macOS) so the installed app can write it without needing access to
# the repo root. Importing surveillance.storage.paths also kicks off a one-time
# migration of any pre-existing state files from the repo root to the
# new platform locations.
# Author: Bloodawn (KheivenD), 2026-05-14 (installer prep).
try:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
    from surveillance.storage.paths import cache_dir as _cache_dir  # noqa: E402
    _SYNC_STAMP = _cache_dir() / "uv_sync_stamp"
except Exception:  # noqa: BLE001
    # If platformdirs isn't installed yet (very first launch on a fresh
    # clone, before uv sync has run), fall back to the old repo-root
    # location. After the first sync this path won't be hit again.
    _SYNC_STAMP = _REPO_ROOT / ".uv_sync_stamp"


def _pyproject_fingerprint() -> str:
    """Hash the inputs that would change what `uv sync` resolves.

    If pyproject.toml or uv.lock changes, we need to re-sync. Otherwise
    we can skip the sync entirely on subsequent launches.
    """
    h = hashlib.sha256()
    for f in (_PYPROJECT, _UV_LOCK):
        try:
            h.update(f.read_bytes())
        except FileNotFoundError:
            h.update(f"missing:{f.name}".encode())
    return h.hexdigest()


def _running_inside_uv() -> bool:
    """Best-effort detection of whether we were spawned by ``uv run``.

    When the user runs ``uv run python run_gui.py`` instead of plain
    ``python run_gui.py``, uv has already sync'd the venv before
    handing us control. Spawning *another* ``uv sync`` from inside
    that uv-managed process can:
      • print a redundant lock-acquired/released noise wall, or
      • on Windows, briefly fail with "the process cannot access the file
        because it is being used by another process" while uv still holds
        the project lock - which surfaces to the user as an error message
        even though the dashboard would otherwise start fine.

    uv exposes ``UV_PROJECT_ENVIRONMENT`` (and reliably sets ``VIRTUAL_ENV``
    + ``UV``) when invoking commands via ``uv run``. We treat presence of
    either as a strong hint and skip the recursive sync - uv has already
    installed whatever the lockfile says, including extras passed on the
    command line.

    Author: Bloodawn (KheivenD), 2026-05-03 (run_gui hardening).
    """
    if os.environ.get("UV_PROJECT_ENVIRONMENT"):
        return True
    # `uv run` exports its own binary path so children can invoke it back.
    if os.environ.get("UV"):
        return True
    # Fallback: if VIRTUAL_ENV points inside the repo's .venv AND the
    # parent process command line mentions uv. Cheap heuristic.
    venv = os.environ.get("VIRTUAL_ENV", "")
    if venv and Path(venv).resolve().parent == _REPO_ROOT:
        # We're already inside the project venv - running another sync
        # would just churn for nothing.
        return True
    return False


def _ensure_extras_installed(extras: list[str], skip: bool = False) -> None:
    """Run ``uv sync --extra X --extra Y`` once when inputs change.

    Idempotent: writes a stamp file with the pyproject+lock hash and
    skips on subsequent launches if nothing relevant changed. Best-effort
    - failures log a warning and never block dashboard startup.

    Skips entirely when invoked under ``uv run`` (see _running_inside_uv);
    that path expects extras to be passed on the uv-run command line, e.g.:
        uv run --extra enhance python run_gui.py

    Author: Bloodawn (KheivenD)
    """
    if skip:
        print("  [skip] --no-sync passed, not running uv sync")
        return

    if _running_inside_uv():
        # uv already managed the venv - don't recurse. Print a hint about
        # how to pull in the AI extras under uv run.
        print("  [skip] running inside `uv run` - uv already sync'd the venv")
        print("         If super-resolution ('enhance') is missing, exit and run:")
        print("           uv run --extra enhance python run_gui.py")
        return

    fingerprint = _pyproject_fingerprint()
    last = _SYNC_STAMP.read_text().strip() if _SYNC_STAMP.exists() else ""
    if last == fingerprint:
        # Inputs unchanged since last successful sync - nothing to do.
        print(f"  [ok]   extras already in sync ({', '.join(extras)})")
        return

    uv = shutil.which("uv")
    if not uv:
        print("  [warn] 'uv' not on PATH; skipping auto-install of extras")
        print("         Install uv from https://astral.sh/uv to enable AI features,")
        print("         or install the 'enhance' extra yourself: uv sync --extra enhance")
        return

    # --inexact: only add the extras. A plain sync removes every package not
    # in uv.lock, which uninstalls the plate reader install_plates.ps1 adds.
    cmd = [uv, "sync", "--inexact"]
    for ex in extras:
        cmd.extend(["--extra", ex])
    print(f"  [sync] {' '.join(cmd)}")
    print( "         (one-time install - only re-runs when pyproject/uv.lock changes)")
    t0 = time.perf_counter()
    try:
        # Inherit stdout/stderr so the operator can see download progress.
        result = subprocess.run(cmd, cwd=_REPO_ROOT, check=False)
        dt = time.perf_counter() - t0
        if result.returncode == 0:
            _SYNC_STAMP.write_text(fingerprint)
            print(f"  [ok]   uv sync finished in {dt:.1f}s")
        else:
            print(f"  [warn] uv sync exited {result.returncode} after {dt:.1f}s - "
                  "extras may not be installed. Dashboard will start anyway.")
    except Exception as exc:  # noqa: BLE001
        print(f"  [warn] uv sync raised {type(exc).__name__}: {exc}")
        print("         Dashboard will start anyway with missing extras.")


def _open_browser(host: str, port: int):
    h = "localhost" if host == "0.0.0.0" else host
    webbrowser.open(f"http://{h}:{port}")


def main():
    """Entry point usable from a frozen launcher or `python -m run_gui`.

    Previously the entire startup sequence lived inside the
    ``if __name__ == "__main__":`` block. That worked for `python
    run_gui.py` but made it impossible for the PyInstaller launcher
    (installer/launcher.py) to call us without spawning a subprocess.
    Wrapping it in a function lets the frozen exe import and invoke
    main() directly, which is faster and gives us proper exception
    propagation back into the launcher's friendly error dialog.
    Behavior is unchanged for source-mode runs.
    Author: Bloodawn (KheivenD), 2026-05-14 (installer prep).
    """
    # Frozen Windows builds run with a hidden console whose default code page is
    # cp1252. Our banners and pipeline logs use box-drawing glyphs (━), which
    # raise UnicodeEncodeError on cp1252 and crash the app on launch (caught by
    # the installer smoke test). Force UTF-8 (best effort) before anything
    # prints - this also reconfigures the same sys.stderr object the logging
    # console handler binds to. Author: Bloodawn (KheivenD), 2026-06-02
    # (frozen-console encoding fix, surfaced by the M1 TASK 1.4 smoke test).
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - older/odd streams may lack reconfigure
            pass

    # Keep a copy of this terminal output for the Dev tab. The installed app
    # has no console, so this is the only place its user can read it.
    try:
        from surveillance.server import terminal_capture
        terminal_capture.install()
    except Exception as exc:  # noqa: BLE001 - a log file never blocks startup
        print(f"  [warn] terminal log unavailable: {exc}")

    parser = argparse.ArgumentParser(description="SVCS Web Dashboard")
    parser.add_argument("--host", default="127.0.0.1",
                        help="Bind address (default: 127.0.0.1, this machine only). "
                             "Use 0.0.0.0 for LAN access; that requires credentials.")
    parser.add_argument("--port", type=int, default=5000, help="Port (default: 5000)")
    parser.add_argument("--no-browser", action="store_true",
                        help="Server only: open no window and no browser")
    parser.add_argument("--browser", action="store_true",
                        help="Open the dashboard in the web browser instead of "
                             "the SVCS window")
    parser.add_argument("--no-sync", action="store_true",
                        help="Skip the auto `uv sync --extra enhance` "
                             "check that runs when pyproject.toml has changed.")
    parser.add_argument("--username", default=None,
                        help="Dashboard Basic-Auth username (or set "
                             "SVCS_DASHBOARD_USER). Required for non-localhost binds.")
    parser.add_argument("--password", default=None,
                        help="Dashboard Basic-Auth password. Prefer the "
                             "SVCS_DASHBOARD_PASSWORD environment variable: "
                             "an argument is visible in the process list.")
    parser.add_argument("--http-on-network", action="store_true",
                        default=os.environ.get("SVCS_HTTP_ON_NETWORK", "").strip().lower()
                        in ("1", "true", "yes"),
                        help="Also serve plain HTTP on --host. By default a network "
                             "bind keeps plain HTTP on this machine and reaches the "
                             "network over HTTPS only (env SVCS_HTTP_ON_NETWORK=1).")
    parser.add_argument("--no-auth", action="store_true",
                        help="Allow a non-localhost bind WITHOUT authentication "
                             "(not recommended on an untrusted network).")
    args = parser.parse_args()

    # Build edition (R4 Phase 4)
    # The "field" (offline, local-compression-only) build force-binds to
    # 127.0.0.1 - it has no server surface (no RTSP/HLS, TOOLS hidden) and must
    # never be exposed on the network - and turns telemetry off (offline).
    # First-party and always bundled: a failure here must stop the launch, not
    # silently turn the offline build into the server edition.
    from surveillance.server.edition import get_edition, is_field
    _edition = get_edition()
    if is_field(_edition):
        if args.host not in ("127.0.0.1", "localhost", "::1"):
            print(f"  [field] offline build: overriding --host {args.host} -> 127.0.0.1 "
                  "(the field build is local-only and never binds the network).")
        args.host = "127.0.0.1"
        # Offline build: hard kill-switch on usage stats (surveillance.telemetry.usage_stats
        # honours SVCS_DISABLE_USAGE_STATS even if consent was previously given).
        os.environ["SVCS_DISABLE_USAGE_STATS"] = "1"
        os.environ.setdefault("SVCS_EDITION", "field")

    # Crash reporting (opt-in)
    # Wire Sentry BEFORE we import surveillance.server.app so unhandled errors during
    # Flask startup are also captured. The helper is a no-op unless the
    # user has both installed sentry-sdk (via the [crash-reporting] extra)
    # and set SVCS_ENABLE_SENTRY=1 with a valid SENTRY_DSN. The casual
    # install never phones home. See src/surveillance/telemetry/crash_reporting.py for the
    # full PII / scrubbing policy.
    # Author: Bloodawn (KheivenD), 2026-05-14 (audit item: crash reporting).
    try:
        from surveillance.telemetry.crash_reporting import init_crash_reporting
        init_crash_reporting()
    except Exception:  # noqa: BLE001
        # Crash reporting must NEVER block the app from launching. If
        # anything goes wrong here we silently fall back to no Sentry.
        pass

    # The desktop window, unless the caller asked for a browser or for neither.
    desktop = None
    if not args.no_browser and not args.browser:
        from surveillance.server import desktop as _desktop
        if _desktop.available():
            desktop = _desktop
    # SVCS already running: show it, and do not start a second copy of its
    # background work (auto compress, hardware sampler).
    if desktop and desktop.answers(f"http://127.0.0.1:{args.port}"):
        desktop.run_window(f"http://127.0.0.1:{args.port}")
        return

    print(f"\n{'━'*55}")
    print("  SVCS Dashboard")
    print(f"  http://{args.host}:{args.port}")
    print(f"{'━'*55}")
    # Make sure the AI extras are installed before we load the Flask app
    # (surveillance.server.app imports modules that lazily reference paddleocr/realesrgan).
    # First-run: ~1-3 minutes for the heavy installs; subsequent launches
    # are instant because the stamp file matches.
    # The default install only auto-installs `enhance`.
    # The plate reader is intentionally NOT pulled in here: the `plates`
    # extra swaps in headless OpenCV and breaks background subtraction.
    # scripts/dev/install_plates.ps1 installs the ONNX reader safely instead.
    # Author: Bloodawn (KheivenD), 2026-05-14.
    _ensure_extras_installed(["enhance"], skip=args.no_sync)

    print(f"{'━'*55}")
    print(f"  Drop test videos into:  {Path('data').resolve()}")
    print(f"  Outputs written to:     {Path('outputs').resolve()}")
    print("  Press Ctrl+C to stop.")
    print(f"{'━'*55}\n")

    # Import the Flask app NOW (after extras are installed) so any
    # top-level imports inside surveillance.server.app see the new packages. Wrapped
    # with a friendly error message because a missing core dep here
    # used to surface as an opaque ImportError dump.
    # Author: Bloodawn (KheivenD), 2026-05-03 (run_gui hardening).
    try:
        # Use the app factory so the always-on hardware sampler starts (it is
        # no longer started at import time as of the TASK 1.2 gui refactor).
        from surveillance.server.app import create_app  # noqa: E402
        app = create_app()
    except ModuleNotFoundError as exc:
        missing = exc.name or str(exc)
        print(f"\n  [fatal] Could not import surveillance.server.app - missing module: {missing!r}")
        print( "          Most likely a core dependency wasn't installed in this venv.")
        print( "          Try one of:")
        print( "            • uv sync                                  (installs core deps)")
        print( "            • uv run --extra enhance python run_gui.py")
        print( "            • pip install -e .                          (if not using uv)")
        print(f"          Full error: {exc}")
        sys.exit(2)
    except Exception as exc:  # noqa: BLE001
        print(f"\n  [fatal] Could not import surveillance.server.app - {type(exc).__name__}: {exc}")
        print( "          Run with PYTHONFAULTHANDLER=1 or python -X dev for more detail.")
        raise

    # Dashboard auth policy (TASK 4.4)
    # A non-localhost bind exposes the dashboard on the network; require auth
    # (or an explicit --no-auth) before we ever call app.run().
    try:
        from surveillance.server.security.auth import (decide_auth, install_basic_auth, AuthConfigError,
                              bind_exposure_warning, plain_http_host)
        decision = decide_auth(args.host, no_auth=args.no_auth,
                               username=args.username, password=args.password)
    except AuthConfigError as exc:
        print(f"\n  [fatal] {exc}")
        sys.exit(2)
    if decision.auth_enabled:
        install_basic_auth(app, decision.username, decision.password)
        print(f"  Dashboard auth:  ENABLED (user {decision.username!r})")
    elif decision.auth_required:
        print("  Dashboard auth:  DISABLED via --no-auth - exposed on the "
              f"network at {args.host} with NO login.")

    # Plain HTTP carries the Basic Auth password in cleartext, so a network
    # bind keeps it on loopback and the network gets the HTTPS listener only.
    http_host = plain_http_host(args.host, http_on_network=args.http_on_network)

    # M0.8: say it out loud when plain HTTP reaches past the local machine.
    _exposure = bind_exposure_warning(http_host)
    if _exposure:
        print(f"\n  [warn] {_exposure}\n")

    port = args.port
    if desktop and not desktop.port_is_free(port):
        port = desktop.free_port()
        print(f"  Port {args.port} is taken; the window uses {port}.")

    if not args.no_browser and not desktop:
        Timer(1.2, _open_browser, args=[http_host, port]).start()

    try:
        # Import it as surveillance.server.security.tls_cert, the module the
        # routes read: the listener state is invisible to /api/tokens otherwise,
        # which then hands the phone a plain http URL with no fingerprint.
        from surveillance.server.security import tls_cert
        _tls = tls_cert.start_https_listener(app, args.host)
        if _tls:
            print(f"  HTTPS for phones: port {_tls['port']}  fingerprint {_tls['fingerprint'][:16]}...")
        if http_host != args.host:
            if _tls:
                print(f"  Plain HTTP:      this computer only (127.0.0.1:{args.port}). "
                      f"Other devices use HTTPS on port {_tls['port']}.")
            else:
                print("  [warn] HTTPS did not start, so the dashboard is only on this "
                      "computer.\n         Fix HTTPS (see the log) or pass "
                      "--http-on-network to serve plain HTTP on the network.")
        serve = functools.partial(app.run, host=http_host, port=port,
                                  debug=False, threaded=True)
        if desktop:
            server = threading.Thread(target=serve, daemon=True, name="svcs-server")
            server.start()
            if not desktop.wait_until_listening(port, server):
                desktop.show_error("SVCS could not start its local server. "
                                   "See the log in %LOCALAPPDATA%\\SVCS.")
                sys.exit(3)
            desktop.run_window(f"http://127.0.0.1:{port}")
        else:
            serve()
    except OSError as exc:
        # Port already in use is the most common Flask startup failure.
        # Win32 reports it as WinError 10048; Linux/macOS as EADDRINUSE.
        if "10048" in str(exc) or "Address already in use" in str(exc):
            print(f"\n  [fatal] Port {args.port} is already in use on {http_host}.")
            print( "          Either close the other process, or pass a different port:")
            print(f"            python run_gui.py --port {args.port + 1}")
            sys.exit(3)
        raise


if __name__ == "__main__":
    main()
