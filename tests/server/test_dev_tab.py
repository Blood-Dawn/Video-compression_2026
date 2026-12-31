"""The Dev tab: terminal capture, the log tail and its routes.

Author: Bloodawn (KheivenD), 2026-12-30.
"""
import io
import logging
import sys

import pytest

from surveillance.server import terminal_capture
from surveillance.server.app import app as flask_app
from surveillance.server.routes import dev_bp


def test_install_copies_both_streams(tmp_path, monkeypatch):
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    handler = logging.StreamHandler(err)
    logging.getLogger().addHandler(handler)
    log_file = tmp_path / "terminal.log"
    try:
        terminal_capture.install(log_file)
        terminal_capture.install(log_file)  # a second call adds nothing
        print("banner line")
        sys.stderr.write("\x1b[31mred\x1b[0m\rprogress 50%\rcam rtsp://me:secret@host/x\n")
        logging.getLogger("dev.test").warning("from an earlier handler")
    finally:
        logging.getLogger().removeHandler(handler)
    text = log_file.read_text(encoding="utf-8")
    assert text.count("=== SVCS started") == 1
    assert "banner line\n" in text
    assert "red\nprogress 50%\ncam rtsp://me:***@host/x\n" in text
    assert "from an earlier handler" in text
    assert "secret" not in text
    assert out.getvalue() == "banner line\n"  # the terminal still gets it
    assert "secret" in err.getvalue()


def test_log_file_rotates(tmp_path):
    log_file = terminal_capture._LogFile(tmp_path / "terminal.log", max_bytes=20)
    log_file.append("a" * 15)
    log_file.append("b" * 15)
    assert (tmp_path / "terminal.log.1").read_text() == "a" * 15 + "\n"
    assert (tmp_path / "terminal.log").read_text() == "b" * 15 + "\n"


def test_tail_returns_whole_new_lines(tmp_path):
    path = tmp_path / "x.log"
    path.write_bytes(b"one\ntwo\nhalf")
    first = dev_bp.read_tail(path, None)
    assert first == {"text": "one\ntwo\n", "next": 8, "reset": True}
    path.write_bytes(b"one\ntwo\nhalf done\n")
    assert dev_bp.read_tail(path, first["next"]) == {
        "text": "half done\n", "next": 18, "reset": False}
    # A shorter file was rotated or cleared: start over.
    path.write_bytes(b"new\n")
    assert dev_bp.read_tail(path, 18) == {"text": "new\n", "next": 4, "reset": True}


@pytest.mark.parametrize("length", [9, 10])
def test_tail_of_a_big_file_starts_on_a_line(tmp_path, monkeypatch, length):
    monkeypatch.setattr(dev_bp, "_FIRST_READ", length)
    path = tmp_path / "x.log"
    path.write_bytes(b"aaaa\nbbbb\ncccc\n")
    assert dev_bp.read_tail(path, None)["text"] == ("bbbb\ncccc\n" if length == 10 else "cccc\n")


def test_tail_drops_windows_carriage_returns(tmp_path):
    # svcs.log is written in text mode, so Windows ends its lines with CRLF.
    path = tmp_path / "x.log"
    path.write_bytes(b"one\r\ntwo\r\n")
    assert dev_bp.read_tail(path, None) == {"text": "one\ntwo\n", "next": 10, "reset": True}


def test_tail_of_a_missing_file(tmp_path):
    assert dev_bp.read_tail(tmp_path / "no.log", 5) == {"text": "", "next": 0, "reset": True}


def test_output_route(tmp_path, monkeypatch):
    path = tmp_path / "terminal.log"
    path.write_text("hello\n", encoding="utf-8")
    monkeypatch.setattr(dev_bp, "log_path", lambda: path)
    client = flask_app.test_client()
    data = client.get("/api/dev/output").get_json()
    assert data["text"] == "hello\n"
    assert data["paths"]["terminal"] == str(path)
    assert data["paths"]["detailed"].endswith("svcs.log")
    assert client.get("/api/dev/output?source=../etc/passwd").status_code == 400


def test_open_folder_opens_only_the_log_folder(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(dev_bp, "log_path", lambda: tmp_path / "logs" / "terminal.log")
    monkeypatch.setattr(dev_bp.subprocess, "Popen", lambda cmd: opened.append(cmd))
    reply = flask_app.test_client().post("/api/dev/open_logs", json={"path": "/etc"})
    assert reply.status_code == 200
    assert opened[0][1] == str(tmp_path / "logs")


def test_page_has_the_switch_off_by_default():
    page = flask_app.test_client().get("/").get_data(as_text=True)
    assert 'data-tab="dev"' in page
    assert '<div id="dev-viewer" hidden>' in page
    assert "js/dev.js" in page
