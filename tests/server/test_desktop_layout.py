"""The desktop layout and what the window remembers.

Author: Bloodawn (KheivenD), 2026-12-30.
"""
import re
from pathlib import Path
from types import SimpleNamespace

from surveillance.server import desktop, window_state

WEB = Path(__file__).resolve().parents[2] / "src" / "surveillance" / "server" / "web"
SCREEN = SimpleNamespace(x=0, y=0, width=1920, height=1080)


def test_every_section_has_an_icon_for_the_navigation_pane():
    html = (WEB / "templates" / "index.html").read_text(encoding="utf-8")
    css = (WEB / "static" / "css" / "desktop.css").read_text(encoding="utf-8")
    sections = re.findall(r'<button class="tab-btn[^"]*"\s+data-tab="(\w+)"', html)
    assert sections
    for name in sections:
        assert f'.tab-btn[data-tab="{name}"] {{ --nav-icon:' in css, name


def test_layout_stylesheet_is_loaded_and_leaves_phones_alone():
    html = (WEB / "templates" / "index.html").read_text(encoding="utf-8")
    css = (WEB / "static" / "css" / "desktop.css").read_text(encoding="utf-8")
    assert "css/desktop.css" in html
    assert "max-width: 720px" not in css  # phone rules stay where they were


def test_missing_or_damaged_state_means_the_default_window(tmp_path):
    path = tmp_path / "window.json"
    assert window_state.load(path) == {}
    path.write_text("{broken", encoding="utf-8")
    assert window_state.load(path) == {}
    path.write_text("[1, 2]", encoding="utf-8")
    assert window_state.load(path) == {}
    assert window_state.geometry({}, [SCREEN]) == {
        "width": 1440, "height": 900, "maximized": False}


def test_saved_window_comes_back(tmp_path):
    path = tmp_path / "window.json"
    state = {"width": 1600, "height": 1000, "x": 40, "y": 30, "maximized": True, "theme": "dark"}
    window_state.save(path, state)
    assert window_state.load(path) == state
    assert window_state.geometry(state, [SCREEN]) == {
        "width": 1600, "height": 1000, "x": 40, "y": 30, "maximized": True}


def test_position_on_an_unplugged_monitor_is_dropped():
    out = window_state.geometry({"width": 1200, "height": 800, "x": 2500, "y": 100}, [SCREEN])
    assert "x" not in out and "y" not in out


def test_maximized_or_minimized_keeps_the_normal_size():
    tracker = window_state.Tracker({})
    tracker.resized(1300, 850)
    tracker.moved(10, 20)
    tracker.maximized()
    tracker.resized(1920, 1040)
    tracker.moved(-8, -8)
    assert tracker.state == {"width": 1300, "height": 850, "x": 10, "y": 20, "maximized": True}
    tracker.restored()
    tracker.minimized()
    tracker.moved(-32000, -32000)
    assert (tracker.state["x"], tracker.state["y"]) == (10, 20)


def test_theme_from_the_page_is_kept_and_colours_the_title_bar(monkeypatch):
    painted = []
    monkeypatch.setattr(desktop, "_dark_title_bar", lambda hwnd, dark: painted.append((hwnd, dark)))
    api = desktop._Api("http://127.0.0.1:5000")
    api._window = SimpleNamespace(native=SimpleNamespace(
        Handle=SimpleNamespace(ToInt64=lambda: 77)))
    api.set_theme("dark")
    api.set_theme("<script>")
    assert painted == [(77, True)]
    assert api._tracker.state["theme"] == "dark"
