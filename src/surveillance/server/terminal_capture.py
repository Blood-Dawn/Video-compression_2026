"""
A copy of everything SVCS prints to its terminal, kept in a log file.

The installed app has no console window, so the Dev tab reads this file to show
what a developer would have seen in the terminal. ``install`` wraps stdout and
stderr: text still goes where it went before, and each finished line is also
appended to ``<cache_dir>/logs/terminal.log``.

Author: Bloodawn (KheivenD), 2026-12-30.
"""
from __future__ import annotations

import atexit
import logging
import os
import re
import sys
import threading
from datetime import datetime
from pathlib import Path

from surveillance.storage import paths as _paths
from surveillance.telemetry.redact import scrub_url_credentials

FILE_NAME = "terminal.log"
MAX_BYTES = 5_000_000  # then the file moves to terminal.log.1 and starts over

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_LINE_END = re.compile(r"\r\n|\r|\n")


def log_path() -> Path:
    return _paths.cache_dir() / "logs" / FILE_NAME


class _LogFile:
    """The shared file behind both streams. A write failure never reaches the app."""

    def __init__(self, path: Path, max_bytes: int = MAX_BYTES):
        self.path = path
        self.max_bytes = max_bytes
        self.lock = threading.RLock()

    def append(self, line: str) -> None:
        line = scrub_url_credentials(_ANSI.sub("", line))
        data = (line + "\n").encode("utf-8", errors="replace")
        with self.lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._rotate(len(data))
                # Opened per line so another SVCS process, or the user, can
                # rename or delete the file on Windows.
                with open(self.path, "ab") as handle:
                    handle.write(data)
            except OSError:
                pass

    def _rotate(self, incoming: int) -> None:
        try:
            if self.path.stat().st_size + incoming > self.max_bytes:
                os.replace(self.path, self.path.with_name(self.path.name + ".1"))
        except OSError:
            pass  # no file yet, or another process holds it


class Tee:
    """A text stream that passes everything through and records whole lines."""

    def __init__(self, stream, log_file: _LogFile):
        self._stream = stream
        self._log = log_file
        self._partial = ""

    def write(self, text):
        written = self._stream.write(text)
        with self._log.lock:
            *lines, self._partial = _LINE_END.split(self._partial + str(text))
            for line in lines:
                self._log.append(line)
        return written

    def finish(self) -> None:
        """Record a last line that never got its newline."""
        with self._log.lock:
            if self._partial:
                self._log.append(self._partial)
                self._partial = ""

    def __getattr__(self, name):
        return getattr(self._stream, name)


def install(path: Path | None = None) -> Path:
    """Start copying stdout and stderr into the log file. Safe to call twice."""
    target = path or log_path()
    if isinstance(sys.stdout, Tee) or isinstance(sys.stderr, Tee):
        return target
    log_file = _LogFile(target)
    log_file.append(f"=== SVCS started {datetime.now():%Y-%m-%d %H:%M:%S} ===")
    for name in ("stdout", "stderr"):
        original = getattr(sys, name)
        if original is None:
            continue
        tee = Tee(original, log_file)
        setattr(sys, name, tee)
        # A log handler created earlier still holds the unwrapped stream.
        for handler in logging.getLogger().handlers:
            if type(handler) is logging.StreamHandler and handler.stream is original:
                handler.setStream(tee)
        atexit.register(tee.finish)
    return target
