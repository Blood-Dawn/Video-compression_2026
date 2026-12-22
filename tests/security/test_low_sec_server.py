"""
tests/security/test_low_sec_server.py  (S01-033, S05-008, S06-006, S06-033,
S08-003, S08-081, S10-032, S11-016, S11-064)

Low severity hardening on the server side: bounded query parameters, a
confined archive folder, an upload sweep that respects live uploads, Windows
tools resolved by absolute path, and no HTTPS listener in the field build.
"""

import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.server.routes import ingest_bp as ing  # noqa: E402
from surveillance.server.security import path_safety, tls_cert  # noqa: E402
from surveillance.server.services import nl_query  # noqa: E402


@pytest.fixture()
def client():
    from surveillance.server.app import app
    return app.test_client()


def test_nl_phrase_and_free_text_are_capped():
    parsed = nl_query.parse("zebra " * 500)
    assert len(parsed["explain"]["free_text"]) == nl_query.MAX_FREE_TEXT_TOKENS
    assert len(parsed["clauses"]) == nl_query.MAX_FREE_TEXT_TOKENS


@pytest.mark.parametrize("route", ["/api/nl_search?q=car&limit=abc", "/api/busiest?limit=abc"])
def test_a_non_numeric_limit_is_a_400_not_a_500(client, route, monkeypatch, tmp_path):
    from surveillance.server.routes import queries_bp
    (tmp_path / "metadata.db").write_bytes(b"")
    monkeypatch.setattr(queries_bp, "_get_archive_db_path", lambda: tmp_path / "metadata.db")
    assert client.get(route).status_code == 400


def test_limit_is_clamped_to_a_positive_bound(monkeypatch):
    from flask import Flask
    from surveillance.server.routes import queries_bp
    app = Flask(__name__)
    for raw, want in (("-1", 1), ("0", 1), ("9999", 500), ("30", 30)):
        with app.test_request_context(f"/?limit={raw}"):
            assert queries_bp._limit_arg(20) == want


def test_archive_dir_outside_the_managed_folders_is_ignored(tmp_path, monkeypatch):
    from flask import Flask
    from surveillance.server.services import db_helpers
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(db_helpers, "_output_dir", lambda: out)
    other = tmp_path / "elsewhere"
    other.mkdir()
    with Flask(__name__).test_request_context(f"/?archive_dir={other}"):
        assert db_helpers._get_archive_db_path() == (out / "metadata.db").resolve()


def test_sweep_keeps_a_resumed_upload_and_removes_an_orphan_part(tmp_path, monkeypatch):
    monkeypatch.setattr(ing, "_tmp_dir", lambda: tmp_path)
    old = time.time() - ing._UPLOAD_TTL_SECONDS - 3600
    live_meta, live_part = tmp_path / "live.json", tmp_path / "live.part"
    orphan_part = tmp_path / "orphan.part"
    dead_meta, dead_part = tmp_path / "dead.json", tmp_path / "dead.part"
    for p in (live_meta, live_part, orphan_part, dead_meta, dead_part):
        p.write_bytes(b"x")
    for p in (live_meta, orphan_part, dead_meta, dead_part):
        os.utime(p, (old, old))   # live_part stays fresh: chunks arrived recently
    ing._sweep_stale_uploads()
    assert live_meta.exists() and live_part.exists()
    assert not orphan_part.exists()
    assert not dead_meta.exists() and not dead_part.exists()


def test_sweep_skips_an_upload_whose_lock_is_held(tmp_path, monkeypatch):
    monkeypatch.setattr(ing, "_tmp_dir", lambda: tmp_path)
    old = time.time() - ing._UPLOAD_TTL_SECONDS - 3600
    part = tmp_path / "busy.part"
    part.write_bytes(b"x")
    os.utime(part, (old, old))
    with ing._lock_for("busy"):
        ing._sweep_stale_uploads()
    assert part.exists()


def test_windows_tool_is_absolute_on_windows_and_bare_elsewhere(monkeypatch, tmp_path):
    monkeypatch.setattr(path_safety.os, "name", "posix")
    assert path_safety.windows_tool("powershell") == "powershell"
    monkeypatch.setattr(path_safety.os, "name", "nt")
    root = tmp_path / "Windows"
    exe = root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    monkeypatch.setenv("SystemRoot", str(root))
    assert path_safety.windows_tool("powershell") == str(exe)
    assert path_safety.windows_tool("arp") == "arp"   # stock file missing: fall back


def test_field_edition_starts_no_https_listener(monkeypatch):
    monkeypatch.setenv("SVCS_EDITION", "field")
    monkeypatch.setattr(tls_cert, "ensure_cert", lambda: pytest.fail("a cert was made"))
    assert tls_cert.start_https_listener(object(), "127.0.0.1", 0) is None
