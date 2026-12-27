"""
installer/launcher.py  -  PyInstaller entry point for SVCS desktop.

This is the script PyInstaller bundles as the main executable. Keeping
it tiny and dependency-free makes packaging more predictable: heavyweight
imports (torch, opencv, ultralytics, flask, …) happen inside the regular
``run_gui.py`` flow, not here.

Why not point PyInstaller at run_gui.py directly?

1. ``run_gui.py`` tries to call ``uv sync`` on first run. That makes
   sense in dev (auto-install enhance extras) but is wrong inside a
   frozen .exe: the user almost certainly doesn't have `uv` on PATH
   and there's no pyproject.toml next to the binary anyway. We append
   ``--no-sync`` to argv here so the GUI skips that step.

2. The frozen exe runs from a different cwd than the source tree, and
   ``sys.path`` has to be primed before we try to import ``surveillance``.
   PyInstaller does this through ``_MEIPASS`` (the temp dir it unpacks
   into); we make that explicit so debugging is easier.

3. We may want to drop a single combined Windows + macOS + Linux
   launcher in front of the GUI later (splash screen, license check,
   update prompt). Easier to do that here than to refactor run_gui.

Author: Bloodawn (KheivenD), 2026-05-14 (installer prep).
"""

from __future__ import annotations

import os
import subprocess
import sys
import traceback
from pathlib import Path


def _bundle_root() -> Path:
    """Where do bundled resources (templates, models, etc.) live at runtime?

    When frozen by PyInstaller this is the _MEIPASS temp dir. When run
    from source it's the repo root (one level above installer/).
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def _prime_sys_path() -> None:
    """Make sure both the bundle root and the src/ dir are importable.

    The frozen bundle ships the ``surveillance`` package at its root, so
    ``from surveillance.server import app`` already works. In source mode
    we have to add ``src/`` ourselves because we're being run from
    ``installer/`` instead of from the repo root.
    """
    root = _bundle_root()
    candidates = [root, root / "src"]
    for c in candidates:
        s = str(c)
        if c.exists() and s not in sys.path:
            sys.path.insert(0, s)


def _set_frozen_env() -> None:
    """Tell run_gui to skip the dependency auto-sync step.

    Inside the frozen exe there's no uv, no pyproject, no source tree.
    Letting run_gui try to shell out to ``uv sync`` only produces a
    confusing error popup for the end user. run_gui.py honors a
    ``--no-sync`` argparse flag, so we splice it into sys.argv if it
    isn't already there.
    """
    if getattr(sys, "frozen", False):
        os.environ.setdefault("SVCS_FROZEN", "1")
        os.environ.setdefault("SVCS_BUNDLE_ROOT", str(_bundle_root()))
        if "--no-sync" not in sys.argv:
            sys.argv.append("--no-sync")
        # The desktop install is single-user and local. Bind to localhost so the
        # dashboard auth gate (which requires credentials for any non-localhost
        # bind) does not refuse to start the double-click app. A user who wants
        # LAN access can run the server scenario (Docker / source) instead.
        if "--host" not in sys.argv:
            sys.argv.extend(["--host", "127.0.0.1"])


def _windowed_setup() -> None:
    """Make the windowed (no console) Windows build behave.

    With no console, sys.stdout and sys.stderr are None, so prints go to a log
    file instead. Child programs (FFmpeg, PowerShell) would each flash a console
    window of their own, so they are started without one.
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    if sys.stdout is None or sys.stderr is None:
        folder = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "SVCS"
        folder.mkdir(parents=True, exist_ok=True)
        # Line buffered so the log is complete even if the app is killed.
        path = folder / "desktop.log"
        # Append: a second launch must not wipe the log of the copy already
        # running. Start over only once the file has grown large.
        mode = "w" if path.is_file() and path.stat().st_size > 5_000_000 else "a"
        log_file = open(path, mode, encoding="utf-8",  # noqa: SIM115
                        errors="replace", buffering=1)
        sys.stdout = sys.stdout or log_file
        sys.stderr = sys.stderr or log_file

    class _QuietPopen(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            flags = kwargs.get("creationflags", 0)
            if not flags & (subprocess.CREATE_NEW_CONSOLE | subprocess.DETACHED_PROCESS):
                kwargs["creationflags"] = flags | subprocess.CREATE_NO_WINDOW
            super().__init__(*args, **kwargs)

    subprocess.Popen = _QuietPopen


def _report_failure() -> None:
    """The windowed app has no console, so say on screen that it did not start."""
    if not getattr(sys, "frozen", False) or "--no-browser" in sys.argv:
        return  # source runs print to the terminal; servers must not block
    try:
        from surveillance.server.desktop import show_error

        show_error("SVCS stopped with an error. Details are in "
                   "desktop.log in %LOCALAPPDATA%\\SVCS.")
    except Exception:  # noqa: BLE001 - never hide the original failure
        traceback.print_exc()


def main() -> int:
    _windowed_setup()
    _prime_sys_path()
    _set_frozen_env()

    try:
        # Delayed import: keeps PyInstaller's startup phase fast and
        # lets us catch import errors with a clean message instead of
        # the default Python traceback dialog. run_gui.py lives at the
        # repo root (not under src/surveillance/server/) and re-exports main().
        from run_gui import main as run_gui_main
    except Exception:  # noqa: BLE001  - top-level startup must not crash silently
        sys.stderr.write(
            "SVCS failed to start while importing the dashboard.\n"
            "Please report this with the traceback below.\n\n"
        )
        traceback.print_exc()
        # Hold the window open so the user can read the error on
        # Windows when launched via double-click.
        if getattr(sys, "frozen", False) and sys.stdin and sys.stdin.isatty():
            input("\nPress Enter to close...")
        return 1

    try:
        run_gui_main()
        return 0
    except KeyboardInterrupt:
        return 0
    except SystemExit as e:
        code = int(e.code) if isinstance(e.code, int) else 0
        if code:
            _report_failure()
        return code
    except Exception:  # noqa: BLE001
        sys.stderr.write("SVCS crashed. Traceback follows.\n\n")
        traceback.print_exc()
        _report_failure()
        if getattr(sys, "frozen", False) and sys.stdin and sys.stdin.isatty():
            input("\nPress Enter to close...")
        return 2


if __name__ == "__main__":
    sys.exit(main())
