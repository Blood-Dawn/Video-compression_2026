"""
The desktop window: SVCS in its own window instead of a browser tab.

The window is the system web view (WebView2 on Windows) pointed at the same
local server as before, so every screen is unchanged and the phone app and
Home Assistant keep talking to that server.

Author: Bloodawn (KheivenD), 2026-12-27.
"""
from __future__ import annotations

import socket
import sys
import threading
import time
import urllib.request
from urllib.parse import urlsplit

from surveillance.server.logging_setup import log

TITLE = "SVCS"
_BACKGROUND = "#f4f6fb"

# Same-origin links that open a "new tab" (a result picture, a demo video) would
# otherwise leave for the browser. They open in a second SVCS window. Links to
# other websites are left alone and still go to the browser.
_OWN_LINKS_JS = """
(function () {
  if (window.__svcsDesktop) return;
  window.__svcsDesktop = true;
  function own(url) {
    try { return new URL(url, location.href).origin === location.origin; }
    catch (e) { return false; }
  }
  function show(url) { window.pywebview.api.open_page(new URL(url, location.href).href); }
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[target="_blank"]');
    if (!a || a.hasAttribute('download') || !own(a.href)) return;
    e.preventDefault();
    show(a.href);
  }, true);
  var open = window.open;
  window.open = function (url) {
    if (url && own(url)) { show(url); return null; }
    return open.apply(window, arguments);
  };
})();
"""


def available() -> bool:
    """True when this computer can show the window."""
    if sys.platform != "win32":
        return False
    try:
        import webview  # noqa: F401
    except Exception as exc:  # noqa: BLE001 - a broken .NET runtime raises more than ImportError
        log.warning("Desktop window unavailable: %s", exc)
        return False
    return _has_webview2()


def _has_webview2() -> bool:
    """True when the Edge WebView2 runtime is installed.

    Without it pywebview falls back to the Internet Explorer engine, which
    cannot run the dashboard.
    """
    import winreg

    client = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    places = (
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\{client}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\{client}"),
        (winreg.HKEY_CURRENT_USER, rf"Software\{client}"),
    )
    for hive, path in places:
        try:
            with winreg.OpenKey(hive, path) as key:
                version = winreg.QueryValueEx(key, "pv")[0]
        except OSError:
            continue
        if version and version != "0.0.0.0":
            return True
    return False


def busy_with() -> list[str]:
    """Plain names of the work that would stop if SVCS closed now."""
    from surveillance.server.services import autocompress_runner, deep_search
    from surveillance.server.state import _state_lock, _status

    work = []
    with _state_lock:
        if _status.get("running"):
            work.append("a compression is running")
    if autocompress_runner.is_running():
        work.append("auto compress or the security cam is on")
    if deep_search.status(None)["job"].get("running"):
        work.append("a deep search job is running")
    return work


def _ask_to_quit(work: list[str]) -> bool:
    import ctypes

    text = ("SVCS is still working: " + ", ".join(work) + ".\n\n"
            "Closing stops it. Close anyway?\n"
            "(Choose No, then minimize the window to keep it running.)")
    yes_no, warning, no_is_default, top_most = 0x4, 0x30, 0x100, 0x40000
    answer = ctypes.windll.user32.MessageBoxW(
        None, text, TITLE, yes_no | warning | no_is_default | top_most)
    return answer == 6  # IDYES


def show_error(message: str) -> None:
    """Tell the user about a startup failure when there is no console to read."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, TITLE, 0x10 | 0x40000)


def answers(url: str) -> bool:
    """True when an SVCS server already answers at url."""
    try:
        with urllib.request.urlopen(url + "/api/status", timeout=1.5) as reply:  # noqa: S310 - loopback
            return b'"setup_complete"' in reply.read(20000)
    except (OSError, ValueError):
        return False


def port_is_free(port: int) -> bool:
    """True when nothing answers on this computer's port."""
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) != 0


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_until_listening(port: int, server: threading.Thread, seconds: float = 30) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and server.is_alive():
        if not port_is_free(port):
            return True
        time.sleep(0.1)
    return False


class _Api:
    """What the page may ask the window to do."""

    def __init__(self, base: str):
        self._origin = urlsplit(base)[:2]

    def open_page(self, url: str) -> None:
        """Open one of SVCS's own pages in another window."""
        import webview

        if urlsplit(str(url))[:2] == self._origin:
            webview.create_window(TITLE, url, width=1000, height=700)


def _match_fullscreen(form, wanted: bool) -> None:
    """Make the window cover the screen exactly when the page is fullscreen."""
    if bool(wanted) == bool(form.is_fullscreen):
        return
    form.toggle_fullscreen()
    if not wanted:
        form.WindowState = form.old_state  # pywebview forgets "maximized"


def _follow_fullscreen(window) -> None:
    """WebView2 only fills its window with a fullscreen video; grow the window too."""
    from System import Action  # pythonnet, present wherever the window is

    form = window.native

    def attach():
        def changed(sender, _args):
            _match_fullscreen(form, sender.ContainsFullScreenElement)

        form.browser.webview.CoreWebView2.ContainsFullScreenElementChanged += changed

    form.Invoke(Action(attach))  # WebView2 may only be touched on its own thread


def run_window(url: str) -> None:
    """Show the window and block until the user closes it."""
    import webview

    from surveillance.storage.paths import data_dir

    webview.settings["ALLOW_DOWNLOADS"] = True  # "Save profile" and saved clips

    window = webview.create_window(
        TITLE, url, width=1440, height=900, min_size=(900, 600),
        background_color=_BACKGROUND, text_select=True, zoomable=True,
        js_api=_Api(url),
    )

    followed = []

    def on_loaded():
        window.run_js(_OWN_LINKS_JS)
        if not followed:  # "loaded" fires again after every page reload
            followed.append(True)
            _follow_fullscreen(window)

    def on_closing():
        work = busy_with()
        return not work or _ask_to_quit(work)

    window.events.loaded += on_loaded
    window.events.closing += on_closing

    # private_mode (the default) forgets the theme and view choices on every exit.
    webview.start(gui="edgechromium", private_mode=False,
                  storage_path=str(data_dir() / "webview"))
