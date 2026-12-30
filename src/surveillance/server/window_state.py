"""
Where the desktop window was last: size, position, maximized and theme.

Kept in window.json in the data folder so SVCS reopens the way it was left.
A missing or damaged file means the default window.

Author: Bloodawn (KheivenD), 2026-12-30.
"""
from __future__ import annotations

import json
from pathlib import Path

from surveillance.server.logging_setup import log

DEFAULT_SIZE = (1440, 900)
MIN_SIZE = (900, 600)
_KEYS = ("width", "height", "x", "y", "maximized", "theme")


def load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {key: data[key] for key in _KEYS if key in data}


def save(path: Path, state: dict) -> None:
    try:
        path.write_text(json.dumps(state), encoding="utf-8")
    except OSError as exc:
        log.warning("Could not save the window position: %s", exc)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def geometry(state: dict, screens) -> dict:
    """Window arguments for a saved state.

    The position is used only when the middle of the title bar would land on a
    screen that is connected now, so an unplugged monitor cannot hide the window.
    """
    width, height = state.get("width"), state.get("height")
    if not (_is_int(width) and _is_int(height)):
        width, height = DEFAULT_SIZE
    out = {
        "width": max(width, MIN_SIZE[0]),
        "height": max(height, MIN_SIZE[1]),
        "maximized": state.get("maximized") is True,
    }
    x, y = state.get("x"), state.get("y")
    if _is_int(x) and _is_int(y):
        grab_x, grab_y = x + out["width"] // 2, y + 10
        if any(s.x <= grab_x < s.x + s.width and s.y <= grab_y < s.y + s.height
               for s in screens):
            out.update(x=x, y=y)
    return out


class Tracker:
    """Follows the window while it is open. Size and position are only recorded
    while it is a normal window, so closing it maximized or minimized keeps the
    size it had before."""

    def __init__(self, state: dict):
        self.state = dict(state)
        self._normal = not self.state.get("maximized")

    def maximized(self) -> None:
        self._normal = False
        self.state["maximized"] = True

    def minimized(self) -> None:
        self._normal = False

    def restored(self) -> None:
        self._normal = True
        self.state["maximized"] = False

    def resized(self, width, height) -> None:
        if self._normal and width >= MIN_SIZE[0] and height >= MIN_SIZE[1]:
            self.state.update(width=int(width), height=int(height))

    def moved(self, x, y) -> None:
        # Windows parks a minimized window far off screen.
        if self._normal and x > -30000 and y > -30000:
            self.state.update(x=int(x), y=int(y))
