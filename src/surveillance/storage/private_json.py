"""Atomic JSON writes for files that hold secrets."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path


def write_private_json(path: Path, payload: dict) -> None:
    """Write ``payload`` to ``path`` so it is never readable by other users.

    The temp file is created 0o600 (so the secret is never exposed under the
    default umask) and swapped in with ``os.replace``, so a crash leaves the
    previous file intact. Raises OSError on failure.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, indent=2))
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
