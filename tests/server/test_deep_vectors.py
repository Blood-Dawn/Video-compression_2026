"""The in-memory copy of Deep search's vectors stays true to the database."""
import numpy as np

from surveillance.server.services import deep_vectors
from surveillance.storage.db import deep_objects
from surveillance.storage.db.schema import initialize_database


def _object(value, views=2):
    vec = np.full((views, 768), value, dtype=np.float16)
    return {"name": "car", "first_s": 0, "last_s": 1, "moved": True, "box": [0, 0, 1, 1],
            "colors": {}, "plate": None, "vec": vec.tobytes(), "thumb": b"x"}


def _save(db, name, values, when="2026-01-01T00:00:00", views=2):
    return deep_objects.save(db, name, 1.0, when, [_object(v, views) for v in values])


def _values(table):
    return sorted(float(row[0, 0]) for row in table.views)


def test_new_scans_are_added_and_deleted_ones_dropped(tmp_path, monkeypatch):
    db = tmp_path / "metadata.db"
    initialize_database(db)
    deep_objects.ensure_tables(db)
    first = _save(db, "a.mp4", [1, 2])
    assert _values(deep_vectors.current(db)) == [1, 2]

    loaded = []
    read = deep_objects.vectors
    monkeypatch.setattr(deep_objects, "vectors",
                        lambda path, ids: loaded.extend(ids) or read(path, ids))
    _save(db, "b.mp4", [3])
    assert _values(deep_vectors.current(db)) == [1, 2, 3]
    assert len(loaded) == 1                 # only the new one was read

    deep_objects.forget(db, first)
    table = deep_vectors.current(db)
    assert _values(table) == [3] and len(loaded) == 1
    assert table.rows([table.ids[0], 999]).tolist() == [0, -1]


def test_a_database_made_again_is_not_mistaken_for_the_old_one(tmp_path):
    db = tmp_path / "metadata.db"
    for value, when in ((1, "2026-01-01T00:00:00"), (2, "2026-02-02T00:00:00")):
        for leftover in tmp_path.glob("metadata.db*"):
            leftover.unlink()
        initialize_database(db)
        deep_objects.ensure_tables(db)
        _save(db, "a.mp4", [value], when)
        assert _values(deep_vectors.current(db)) == [value]


def test_an_object_with_one_picture_scores_like_it_did(tmp_path):
    db = tmp_path / "metadata.db"
    initialize_database(db)
    deep_objects.ensure_tables(db)
    _save(db, "a.mp4", [2], views=1)
    assert deep_vectors.current(db).views.shape == (1, 2, 768)
    assert _values(deep_vectors.current(db)) == [2]
