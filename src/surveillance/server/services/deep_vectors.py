"""
Deep search's vectors, kept in memory so a search compares them all at once.

Reading every vector from the database and comparing them one object at a time
made a search over a large library take about a second. The copy here is
brought up to date on each search, reading only the rows it does not have.
It takes 6 KB per object, about 120 MB for twenty thousand of them.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from surveillance.storage.db import deep_objects

_VIEWS = 2          # pictures embedded per object
_WIDTH = 768


@dataclass(frozen=True)
class Table:
    keys: list[tuple[int, str]]     # (object id, when its video was scanned)
    ids: np.ndarray                 # object ids, ascending
    views: np.ndarray               # (objects, _VIEWS, _WIDTH) float32

    def rows(self, ids) -> np.ndarray:
        """Where each id is in ``views``; -1 for one that is not here."""
        ids = np.asarray(ids, dtype=np.int64)
        if not len(self.ids):
            return np.full(len(ids), -1)
        where = np.searchsorted(self.ids, ids).clip(max=len(self.ids) - 1)
        return np.where(self.ids[where] == ids, where, -1)

    def similarity(self, rows: np.ndarray, targets: np.ndarray) -> np.ndarray:
        """(len(rows), _VIEWS, len(targets)): every picture against every target."""
        # A few rows are cheaper to pick out first; most of them, to pick after.
        few = len(rows) < len(self.ids) // 4
        views = self.views[rows] if few else self.views
        # One flat product: a stack of small ones does not reach the fast BLAS path.
        out = (views.reshape(-1, _WIDTH) @ targets.T).reshape(len(views), _VIEWS, len(targets))
        return out if few else out[rows]


def _empty() -> Table:
    return Table([], np.empty(0, np.int64), np.empty((0, _VIEWS, _WIDTH), np.float32))


_lock = threading.Lock()
_held: tuple[str, Table] = ("", _empty())


def _views(blob: bytes) -> np.ndarray:
    stored = np.frombuffer(blob, dtype=np.float16).reshape(-1, _WIDTH)
    # An object seen once has one picture; repeating it changes no score.
    return stored[[min(i, len(stored) - 1) for i in range(_VIEWS)]]


def _updated(db_path: Path, old: Table) -> Table:
    keys = deep_objects.keys(db_path)
    if keys == old.keys:
        return old
    have = {key: row for row, key in enumerate(old.keys)}
    fresh = deep_objects.vectors(db_path, [key[0] for key in keys if key not in have])
    # A scan removed between the two reads is simply left out.
    keys = [key for key in keys if key in have or key[0] in fresh]
    views = np.empty((len(keys), _VIEWS, _WIDTH), np.float32)
    for row, key in enumerate(keys):
        views[row] = old.views[have[key]] if key in have else _views(fresh[key[0]])
    return Table(keys, np.array([key[0] for key in keys], np.int64), views)


def current(db_path: Path) -> Table:
    """The vectors as the database has them now."""
    global _held
    path = str(db_path)
    with _lock:
        held_path, table = _held
        table = _updated(db_path, table if held_path == path else _empty())
        _held = (path, table)
        return table
