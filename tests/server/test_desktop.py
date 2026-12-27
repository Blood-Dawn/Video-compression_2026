"""The desktop window wiring (surveillance/server/desktop.py and run_gui).

The window itself needs Windows and WebView2, so it is replaced by a recorder.

Author: Bloodawn (KheivenD), 2026-12-27.
"""

import socket
import sys
import threading

import pytest

from surveillance.server import desktop


def _start(monkeypatch, argv, *, window=True, running=False):
    """Run run_gui.main() with a fake app and window; return what happened."""
    monkeypatch.setenv("SVCS_EDITION", "server")
    monkeypatch.setattr(sys, "argv", ["run_gui.py", "--no-sync", *argv])

    import run_gui
    seen = {"windows": [], "served": [], "browser": []}
    release = threading.Event()

    class _FakeApp:
        def run(self, host=None, port=None, **kw):
            seen["served"].append(port)
            release.wait(5)

    class _Timer:
        def __init__(self, delay, fn, args=()):
            self.args = args

        def start(self):
            seen["browser"].append(self.args)

    monkeypatch.setattr(run_gui, "Timer", _Timer)
    monkeypatch.setattr(run_gui, "_ensure_extras_installed", lambda *a, **k: None)
    import surveillance.server.app as gui_app
    monkeypatch.setattr(gui_app, "create_app", lambda: _FakeApp())
    from surveillance.server.security import tls_cert
    monkeypatch.setattr(tls_cert, "start_https_listener", lambda *a, **k: None)
    monkeypatch.setattr(desktop, "available", lambda: window)
    monkeypatch.setattr(desktop, "answers", lambda url: running)
    monkeypatch.setattr(desktop, "port_is_free", lambda port: True)
    monkeypatch.setattr(desktop, "wait_until_listening", lambda *a, **k: True)
    monkeypatch.setattr(desktop, "run_window", seen["windows"].append)

    release_now = None if window else release.set
    if release_now:
        release_now()
    try:
        run_gui.main()
    finally:
        release.set()
    return seen


def test_window_opens_instead_of_the_browser(monkeypatch):
    seen = _start(monkeypatch, ["--port", "5055"])
    assert seen["windows"] == ["http://127.0.0.1:5055"]
    assert seen["browser"] == []


@pytest.mark.parametrize("flag", ["--browser", "--no-browser"])
def test_flags_skip_the_window(monkeypatch, flag):
    seen = _start(monkeypatch, [flag], window=True)
    assert seen["windows"] == []
    assert bool(seen["browser"]) == (flag == "--browser")


def test_computer_without_the_window_uses_the_browser(monkeypatch):
    seen = _start(monkeypatch, [], window=False)
    assert seen["windows"] == []
    assert seen["browser"]


def test_second_launch_shows_the_running_app(monkeypatch):
    seen = _start(monkeypatch, ["--port", "5055"], running=True)
    assert seen["windows"] == ["http://127.0.0.1:5055"]
    assert seen["served"] == []


def test_port_checks():
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        assert not desktop.port_is_free(port)
    assert desktop.port_is_free(desktop.free_port())


def test_idle_app_closes_without_asking():
    assert desktop.busy_with() == []


def test_running_compression_is_reported(monkeypatch):
    from surveillance.server.state import _status

    monkeypatch.setitem(_status, "running", True)
    assert desktop.busy_with() == ["a compression is running"]


def test_only_own_pages_open_in_a_second_window(monkeypatch):
    opened = []

    class _Webview:
        @staticmethod
        def create_window(title, url, **kw):
            opened.append(url)

    monkeypatch.setitem(sys.modules, "webview", _Webview)
    api = desktop._Api("http://127.0.0.1:5000")
    api.open_page("https://example.com/")
    api.open_page("http://127.0.0.1:5000/api/files/thumb?x=1")
    assert opened == ["http://127.0.0.1:5000/api/files/thumb?x=1"]

@pytest.mark.parametrize("was_full, wanted, toggles", [
    (False, True, 1), (True, False, 1), (True, True, 0), (False, False, 0),
])
def test_window_follows_page_fullscreen(was_full, wanted, toggles):
    class _Form:
        is_fullscreen = was_full
        old_state = "maximized"
        WindowState = "other"
        toggled = 0

        def toggle_fullscreen(self):
            self.toggled += 1

    form = _Form()
    desktop._match_fullscreen(form, wanted)
    assert form.toggled == toggles
    # Leaving fullscreen puts a maximized window back the way it was.
    assert form.WindowState == ("maximized" if was_full and not wanted else "other")


def test_second_launch_keeps_the_running_log(monkeypatch, tmp_path):
    import importlib.util
    import subprocess
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "svcs_launcher", Path(__file__).parents[2] / "installer" / "launcher.py")
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)

    monkeypatch.setattr(subprocess, "Popen", subprocess.Popen)  # restored after
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(subprocess, "CREATE_NEW_CONSOLE", 0x10, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    log = tmp_path / "SVCS" / "desktop.log"
    log.parent.mkdir()
    log.write_text("first copy\n", encoding="utf-8")

    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    launcher._windowed_setup()
    print("second copy")
    sys.stdout.close()

    assert log.read_text(encoding="utf-8") == "first copy\nsecond copy\n"
