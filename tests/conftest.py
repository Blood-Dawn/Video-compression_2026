"""
conftest.py

Pytest configuration shared across all test modules.

Adds src/ to sys.path so every test file can import local modules with
    from surveillance.storage.db import ...
    from surveillance.engine.compression.roi_encoder import ...
without duplicating the sys.path.insert boilerplate.

Fixtures that are used by multiple test files (e.g. tmp_db, tiny_frames)
also live here to avoid repetition.
"""

import sys
from pathlib import Path
import numpy as np
import pytest

# Pipeline runs pick YOLO automatically when yolov8n.onnx is present; keep the
# suite deterministic whether or not the model file is on this machine.
import os  # noqa: E402
os.environ.setdefault("SVCS_NO_AUTO_YOLO", "1")

# Make src/ importable from any test file.
SRC = Path(__file__).parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.server.services import gui_state_persist as _gui_state_persist  # noqa: E402
from surveillance.storage import paths as _paths  # noqa: E402
from surveillance.storage.db import initialize_database, insert_segment  # noqa: E402
from surveillance.events import push_notify as _push_notify  # noqa: E402
from surveillance.events import event_webhook as _event_webhook  # noqa: E402


# ---------------------------------------------------------------------------
# Safety fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def _push_config_dir(tmp_path_factory):
    """ONE directory for the whole session.

    Deliberately session-scoped. Minting a fresh tmp dir per test ran pytest's
    basetemp retention sweep on every one of 1650 tests, and on Windows that
    sweep dies with WinError 32 the moment any earlier test still holds a
    sqlite handle open. One directory, cleaned between tests, costs nothing.
    """
    return tmp_path_factory.mktemp("push_state")


@pytest.fixture(autouse=True)
def _isolate_push_config(_push_config_dir, monkeypatch):
    """No test may read the developer's real push config or notify their phone.

    R6 Track C hung a publisher off job_history.record_job and
    event_log.append_events. It is off by default, but "off by default on THIS
    machine" is not a thing a suite should be trusting, so every test starts
    from an empty config and has to write one itself to opt in.
    """
    path = _push_config_dir / _push_notify.CONFIG_FILENAME
    if path.exists():
        path.unlink()
    monkeypatch.setattr(_push_notify, "config_path", lambda: path)
    yield


@pytest.fixture(scope="session")
def _webhook_config_dir(tmp_path_factory):
    """Same reasoning as _push_config_dir: one session-scoped directory."""
    return tmp_path_factory.mktemp("webhook_state")


@pytest.fixture(autouse=True)
def _isolate_webhook_config(_webhook_config_dir, monkeypatch):
    """No test may read the developer's real webhook config or post to it.

    Same contract as _isolate_push_config: event_webhook.py is wired into
    event_log.append_events and job_history's recorder, off by default, but
    every test starts from an empty config and must opt in explicitly.
    """
    path = _webhook_config_dir / _event_webhook.CONFIG_FILENAME
    if path.exists():
        path.unlink()
    monkeypatch.setattr(_event_webhook, "config_path", lambda: path)
    yield


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_db(tmp_path):
    """Return a path to a freshly initialised, empty SQLite database."""
    db_path = tmp_path / "test.db"
    initialize_database(db_path)
    return db_path


@pytest.fixture
def seeded_db(tmp_db):
    """
    Database pre-populated with three segments across two cameras.

    cam_a: two target segments (recent timestamps)
    cam_b: one background-only segment
    """
    insert_segment(
        timestamp="20260101T000000Z",
        camera_id="cam_a",
        target_detected=True,
        roi_count=2,
        file_size=100_000,
        duration=60.0,
        file_path="cam_a_seg1.mp4",
        db_path=tmp_db,
    )
    insert_segment(
        timestamp="20260101T010000Z",
        camera_id="cam_a",
        target_detected=True,
        roi_count=5,
        file_size=200_000,
        duration=60.0,
        file_path="cam_a_seg2.mp4",
        db_path=tmp_db,
    )
    insert_segment(
        timestamp="20260101T000000Z",
        camera_id="cam_b",
        target_detected=False,
        roi_count=0,
        file_size=50_000,
        duration=60.0,
        file_path="cam_b_seg1.mp4",
        db_path=tmp_db,
    )
    return tmp_db


@pytest.fixture
def tiny_frames():
    """
    A list of 10 tiny (16x16) BGR frames - just enough to test encoding
    without the overhead of realistic video dimensions.
    """
    rng = np.random.default_rng(42)
    return [
        rng.integers(0, 256, (16, 16, 3), dtype=np.uint8)
        for _ in range(10)
    ]


@pytest.fixture(autouse=True)
def _reset_auth_throttle():
    """Clear the failed-auth throttle between tests (M0.2).

    The throttle table in surveillance.server.security.auth is module-global and keyed on the client
    address, and every Flask test client reports the same loopback address. So
    without this, failed-auth attempts accumulate ACROSS test modules and a test
    that legitimately sends a few wrong passwords can inherit a lockout from an
    unrelated earlier test, producing a 429 where it expects a 401. That failure
    would depend on test ordering, which is the worst kind to debug.

    Autouse and suite-wide on purpose: any future test that authenticates gets
    isolation without having to know the throttle exists.
    """
    from surveillance.server.security.auth import _reset_throttle
    _reset_throttle()
    yield
    _reset_throttle()


@pytest.fixture(autouse=True)
def _isolate_gui_state(tmp_path, monkeypatch):
    """Keep tests from writing the developer's real gui_state.json.

    Tests that move the library folder or change retention call
    _save_gui_state(), which used to overwrite the real file under
    %LOCALAPPDATA%. The path is bound at import time, so patch the constant.
    """
    monkeypatch.setattr(_gui_state_persist, "_GUI_STATE_FILE", tmp_path / "gui_state.json")
    yield


@pytest.fixture(autouse=True)
def _isolate_state_files(tmp_path, monkeypatch):
    """Send every user directory (data, config, cache) and state_file() to the test's folder.

    state_file() and camera_frames_dir() resolve through data_dir() and cache_dir()
    at call time, so patching those covers modules that bound state_file by name
    at import (zones_config, device_tokens, upload_sources). Constants computed at
    import time are patched separately above.
    """
    for name in ("data_dir", "config_dir", "cache_dir"):
        def _dir(_name=name):
            d = tmp_path / "userdirs" / _name
            d.mkdir(parents=True, exist_ok=True)
            return d

        monkeypatch.setattr(_paths, name, _dir)

    def _state_file(name, _root=tmp_path / "state"):
        _root.mkdir(parents=True, exist_ok=True)
        return _root / name

    monkeypatch.setattr(_paths, "state_file", _state_file)
    yield