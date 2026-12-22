"""
tests/server/test_update_manager.py

Fall 3.18 - the desktop auto-update pipeline (surveillance.server.services.update_manager):
download the latest installer, verify it against the release's own
SHA256SUMS.txt, and (Windows only) hand off to a detached helper that
installs it and restarts the app.

Covers:
- check_for_update() finding a newer release and staying silent on network
  failure (the full matrix of "which release is newest" - mobile tag
  exclusion, apk-only exclusion, draft exclusion, picking the newest of
  several - stays in test_setup.py's TestUpdateCheck, which now exercises
  this same shared logic through the /api/setup/update_check route).
- _fetch_checksum()'s parsing of a SHA256SUMS.txt-style body.
- The download -> verify -> ready pipeline, including refusing to install on
  a checksum mismatch or a missing/unreachable checksums file.
- install_and_restart()'s phase gating (refuses unless "ready" with a file
  actually on disk) and that it spawns a detached helper rather than running
  the installer itself.
- quit_app_for_update() actually scheduling process exit.
"""

import hashlib
import json
import threading
import time
from pathlib import Path

import pytest

import surveillance.server.services.update_manager as um


class _FakeHTTPResponse:
    """Minimal stand-in for urllib.request.urlopen(...)'s return value."""

    def __init__(self, body: bytes, headers=None):
        self._body = body
        self.headers = headers or {}

    def read(self, n=-1):
        if n is None or n < 0:
            data, self._body = self._body, b""
            return data
        data, self._body = self._body[:n], self._body[n:]
        return data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _reset_state():
    um.reset()
    yield
    um.reset()


def _releases_payload(*releases):
    return json.dumps(list(releases)).encode("utf-8")


def _release(tag, exe_name="SVCS-Setup-999.0.0.exe", checksum=True, exe_asset=True):
    assets = []
    if exe_asset:
        assets.append({
            "name": exe_name,
            "browser_download_url": f"https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1.0.0/{exe_name}",
        })
    if checksum:
        assets.append({
            "name": "SHA256SUMS.txt",
            "browser_download_url": "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1.0.0/SHA256SUMS.txt",
        })
    return {
        "tag_name": tag, "html_url": "https://example.invalid/releases/x",
        "draft": False, "assets": assets,
    }


class TestCheckForUpdate:
    def test_finds_newer_release(self, monkeypatch):
        payload = _releases_payload(_release("v999.0.0"))
        monkeypatch.setattr(
            um.urllib.request, "urlopen",
            lambda req, timeout=5: _FakeHTTPResponse(payload),
        )
        result = um.check_for_update(current_version="1.0.0")
        assert result["checked"] is True
        assert result["update_available"] is True
        assert result["latest_version"] == "v999.0.0"
        assert result["download_url"].endswith(".exe")
        assert result["checksum_url"].endswith("SHA256SUMS.txt")

    def test_older_release_reports_no_update(self, monkeypatch):
        payload = _releases_payload(_release("v0.0.1"))
        monkeypatch.setattr(
            um.urllib.request, "urlopen",
            lambda req, timeout=5: _FakeHTTPResponse(payload),
        )
        result = um.check_for_update(current_version="5.0.0")
        assert result["update_available"] is False

    def test_network_failure_is_silent(self, monkeypatch):
        import urllib.error

        def _boom(req, timeout=5):
            raise urllib.error.URLError("no network")

        monkeypatch.setattr(um.urllib.request, "urlopen", _boom)
        result = um.check_for_update()
        assert result["checked"] is False
        assert result["update_available"] is False


class TestFetchChecksum:
    def test_parses_matching_line(self, monkeypatch):
        digest = "a" * 64
        body = f"{digest}  SVCS-Setup-1.0.0.exe\n".encode()
        monkeypatch.setattr(
            um.urllib.request, "urlopen",
            lambda req, timeout=8: _FakeHTTPResponse(body),
        )
        assert um._fetch_checksum(
            "https://x/SHA256SUMS.txt", "SVCS-Setup-1.0.0.exe"
        ) == digest

    def test_ignores_unrelated_lines_and_binary_marker(self, monkeypatch):
        digest = "b" * 64
        body = (
            "# comment\n"
            f"{'c' * 64}  other-file.exe\n"
            f"{digest} *SVCS-Setup-1.0.0.exe\n"
        ).encode()
        monkeypatch.setattr(
            um.urllib.request, "urlopen",
            lambda req, timeout=8: _FakeHTTPResponse(body),
        )
        assert um._fetch_checksum(
            "https://x/SHA256SUMS.txt", "SVCS-Setup-1.0.0.exe"
        ) == digest

    def test_missing_file_returns_none(self, monkeypatch):
        body = f"{'d' * 64}  SomeOtherInstaller.exe\n".encode()
        monkeypatch.setattr(
            um.urllib.request, "urlopen",
            lambda req, timeout=8: _FakeHTTPResponse(body),
        )
        assert um._fetch_checksum(
            "https://x/SHA256SUMS.txt", "SVCS-Setup-1.0.0.exe"
        ) is None

    def test_network_failure_returns_none(self, monkeypatch):
        import urllib.error

        def _boom(req, timeout=8):
            raise urllib.error.URLError("no network")

        monkeypatch.setattr(um.urllib.request, "urlopen", _boom)
        assert um._fetch_checksum("https://x/SHA256SUMS.txt", "x.exe") is None


class TestDownloadAndVerify:
    def test_successful_download_reaches_ready(self, monkeypatch, tmp_path):
        exe_bytes = b"fake installer bytes " * 100
        digest = hashlib.sha256(exe_bytes).hexdigest()
        name = "SVCS-Setup-999.0.0.exe"
        checksum_body = f"{digest}  {name}\n".encode()

        monkeypatch.setattr(um, "_staging_dir", lambda: tmp_path)

        def _fake_urlopen(req, timeout=30):
            url = getattr(req, "full_url", req)
            if str(url).endswith(".exe"):
                return _FakeHTTPResponse(
                    exe_bytes, headers={"Content-Length": str(len(exe_bytes))}
                )
            return _FakeHTTPResponse(checksum_body)

        monkeypatch.setattr(um.urllib.request, "urlopen", _fake_urlopen)

        info = {
            "latest_version": "v999.0.0",
            "download_url": f"https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1.0.0/{name}",
            "checksum_url": "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1.0.0/SHA256SUMS.txt",
        }
        um._download_and_verify(info)
        status = um.get_status()
        assert status["phase"] == "ready"
        assert status["installer_path"] == str(tmp_path / name)
        assert Path(status["installer_path"]).read_bytes() == exe_bytes

    def test_checksum_mismatch_refuses_and_discards(self, monkeypatch, tmp_path):
        exe_bytes = b"fake installer bytes " * 100
        name = "SVCS-Setup-999.0.0.exe"
        wrong_checksum_body = f"{'0' * 64}  {name}\n".encode()

        monkeypatch.setattr(um, "_staging_dir", lambda: tmp_path)

        def _fake_urlopen(req, timeout=30):
            url = getattr(req, "full_url", req)
            if str(url).endswith(".exe"):
                return _FakeHTTPResponse(
                    exe_bytes, headers={"Content-Length": str(len(exe_bytes))}
                )
            return _FakeHTTPResponse(wrong_checksum_body)

        monkeypatch.setattr(um.urllib.request, "urlopen", _fake_urlopen)

        info = {
            "latest_version": "v999.0.0",
            "download_url": f"https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1.0.0/{name}",
            "checksum_url": "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1.0.0/SHA256SUMS.txt",
        }
        um._download_and_verify(info)
        status = um.get_status()
        assert status["phase"] == "error"
        assert "checksum" in status["error"].lower() or "mismatch" in status["error"].lower()
        assert not (tmp_path / name).exists()

    def test_missing_checksum_url_refuses_to_install(self, monkeypatch, tmp_path):
        exe_bytes = b"fake installer bytes"
        name = "SVCS-Setup-999.0.0.exe"
        monkeypatch.setattr(um, "_staging_dir", lambda: tmp_path)
        monkeypatch.setattr(
            um.urllib.request, "urlopen",
            lambda req, timeout=30: _FakeHTTPResponse(
                exe_bytes, headers={"Content-Length": str(len(exe_bytes))}
            ),
        )
        info = {
            "latest_version": "v999.0.0",
            "download_url": f"https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1.0.0/{name}",
            "checksum_url": None,
        }
        um._download_and_verify(info)
        status = um.get_status()
        assert status["phase"] == "error"
        assert not (tmp_path / name).exists()

    def test_download_failure_sets_error(self, monkeypatch, tmp_path):
        import urllib.error

        monkeypatch.setattr(um, "_staging_dir", lambda: tmp_path)

        def _boom(req, timeout=30):
            raise urllib.error.URLError("no network")

        monkeypatch.setattr(um.urllib.request, "urlopen", _boom)
        info = {
            "latest_version": "v999.0.0",
            "download_url": "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1.0.0/x.exe",
            "checksum_url": None,
        }
        um._download_and_verify(info)
        assert um.get_status()["phase"] == "error"


class TestStartDownload:
    def test_no_update_available_sets_error(self, monkeypatch):
        monkeypatch.setattr(um, "check_for_update", lambda: {
            "update_available": False, "download_url": None, "latest_version": None,
        })
        status = um.start_download()
        assert status["phase"] == "error"

    def test_starts_background_thread_and_completes(self, monkeypatch, tmp_path):
        exe_bytes = b"x" * 1000
        digest = hashlib.sha256(exe_bytes).hexdigest()
        name = "SVCS-Setup-999.0.0.exe"
        checksum_body = f"{digest}  {name}\n".encode()

        monkeypatch.setattr(um, "_staging_dir", lambda: tmp_path)
        monkeypatch.setattr(um, "check_for_update", lambda: {
            "update_available": True,
            "latest_version": "v999.0.0",
            "download_url": f"https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1.0.0/{name}",
            "checksum_url": "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1.0.0/SHA256SUMS.txt",
        })

        def _fake_urlopen(req, timeout=30):
            url = getattr(req, "full_url", req)
            if str(url).endswith(".exe"):
                return _FakeHTTPResponse(
                    exe_bytes, headers={"Content-Length": str(len(exe_bytes))}
                )
            return _FakeHTTPResponse(checksum_body)

        monkeypatch.setattr(um.urllib.request, "urlopen", _fake_urlopen)

        status = um.start_download()
        assert status["phase"] == "downloading"

        deadline = time.time() + 5
        while time.time() < deadline and um.get_status()["phase"] not in ("ready", "error"):
            time.sleep(0.05)
        final = um.get_status()
        assert final["phase"] == "ready", final

    def test_already_in_progress_is_a_noop(self, monkeypatch):
        um._set(phase="downloading")
        calls = []
        monkeypatch.setattr(um, "check_for_update", lambda: calls.append(1))
        status = um.start_download()
        assert status["phase"] == "downloading"
        assert calls == []  # never even re-checked GitHub


def _set_ready(installer):
    import hashlib
    um._set(phase="ready", installer_path=str(installer),
            installer_sha256=hashlib.sha256(installer.read_bytes()).hexdigest())


class _AliveHelper:
    """A Popen stand-in still running when install_and_restart() checks it."""

    def wait(self, timeout=None):
        raise um.subprocess.TimeoutExpired("powershell", timeout)


class TestInstallAndRestart:
    def test_refuses_when_not_ready(self):
        result = um.install_and_restart()
        assert result["ok"] is False

    def test_refuses_when_installer_file_missing(self, tmp_path):
        um._set(phase="ready", installer_path=str(tmp_path / "nope.exe"))
        result = um.install_and_restart()
        assert result["ok"] is False
        assert um.get_status()["phase"] == "error"

    def test_refuses_on_non_windows(self, monkeypatch, tmp_path):
        installer = tmp_path / "SVCS-Setup.exe"
        installer.write_bytes(b"x")
        _set_ready(installer)
        monkeypatch.setattr(um.sys, "platform", "linux")
        result = um.install_and_restart()
        assert result["ok"] is False
        assert "windows" in result["error"].lower()

    def test_spawns_detached_helper_on_windows(self, monkeypatch, tmp_path):
        installer = tmp_path / "SVCS-Setup.exe"
        installer.write_bytes(b"x")
        _set_ready(installer)
        monkeypatch.setattr(um.sys, "platform", "win32")
        monkeypatch.setattr(um, "_staging_dir", lambda: tmp_path)
        monkeypatch.setattr(um, "_HELPER_STARTUP_CHECK_S", 0.01)

        calls = {}

        def _fake_popen(cmd, creationflags=None, close_fds=None):
            calls["cmd"] = cmd
            calls["creationflags"] = creationflags
            return _AliveHelper()

        monkeypatch.setattr(um.subprocess, "Popen", _fake_popen)
        result = um.install_and_restart(app_exe_path=r"C:\Program Files\SVCS\SVCS.exe")
        assert result == {"ok": True, "restarting": True}
        assert um.get_status()["phase"] == "installing"
        assert "cmd" in calls
        assert "powershell" in calls["cmd"][0].lower()
        script = calls["cmd"][-1]
        assert um._ps_quote(installer) in script
        assert "/VERYSILENT" in script
        assert r"'C:\Program Files\SVCS\SVCS.exe'" in script

    def test_helper_is_not_spawned_detached(self, monkeypatch, tmp_path):
        """Windows PowerShell under DETACHED_PROCESS exits before running
        anything, so the helper must get CREATE_NO_WINDOW instead."""
        installer = tmp_path / "SVCS-Setup.exe"
        installer.write_bytes(b"x")
        _set_ready(installer)
        monkeypatch.setattr(um.sys, "platform", "win32")
        monkeypatch.setattr(um, "_staging_dir", lambda: tmp_path)
        monkeypatch.setattr(um, "_HELPER_STARTUP_CHECK_S", 0.01)
        seen = {}

        def _fake_popen(cmd, creationflags=None, close_fds=None):
            seen["flags"] = creationflags
            return _AliveHelper()

        monkeypatch.setattr(um.subprocess, "Popen", _fake_popen)
        um.install_and_restart()
        assert seen["flags"] & 0x00000008 == 0  # DETACHED_PROCESS
        assert seen["flags"] & 0x08000000      # CREATE_NO_WINDOW

    def test_helper_that_dies_at_startup_is_an_error(self, monkeypatch, tmp_path):
        installer = tmp_path / "SVCS-Setup.exe"
        installer.write_bytes(b"x")
        _set_ready(installer)
        monkeypatch.setattr(um.sys, "platform", "win32")
        monkeypatch.setattr(um, "_staging_dir", lambda: tmp_path)

        class _DeadHelper:
            def wait(self, timeout=None):
                return 1

        monkeypatch.setattr(um.subprocess, "Popen", lambda *a, **k: _DeadHelper())
        result = um.install_and_restart()
        assert result["ok"] is False
        assert um.get_status()["phase"] == "error"
        assert str(installer) in result["error"]

    def test_paths_are_single_quoted_literals(self):
        assert um._ps_quote("C:/$me/it's.exe") == "'C:/$me/it''s.exe'"

    def test_popen_failure_sets_error(self, monkeypatch, tmp_path):
        installer = tmp_path / "SVCS-Setup.exe"
        installer.write_bytes(b"x")
        _set_ready(installer)
        monkeypatch.setattr(um.sys, "platform", "win32")
        monkeypatch.setattr(um, "_staging_dir", lambda: tmp_path)

        def _boom(*a, **k):
            raise OSError("no powershell")

        monkeypatch.setattr(um.subprocess, "Popen", _boom)
        result = um.install_and_restart()
        assert result["ok"] is False
        assert um.get_status()["phase"] == "error"


class TestQuitAppForUpdate:
    def test_schedules_exit_on_background_thread(self, monkeypatch):
        called = threading.Event()
        monkeypatch.setattr(um.os, "_exit", lambda code: called.set())
        um.quit_app_for_update(delay_seconds=0.01)
        assert called.wait(timeout=2), "os._exit was not called"


# -- asset URL trust ---------------------------------------------------------

_GOOD = "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1.2.3/SVCS-Setup-1.2.3.exe"


@pytest.mark.parametrize("url", [
    _GOOD,
    "https://GitHub.com/blood-dawn/video-compression_2026/releases/download/v1/SHA256SUMS.txt",
    "https://github.com:443/Blood-Dawn/Video-compression_2026/releases/download/v1/a.exe",
])
def test_trusted_asset_urls_are_accepted(url):
    assert um._is_trusted_asset_url(url) is True


@pytest.mark.parametrize("url", [
    None, 42, "", "not a url",
    "http://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1/a.exe",
    "https://evil.example/Blood-Dawn/Video-compression_2026/releases/download/v1/a.exe",
    "https://github.com.evil.example/Blood-Dawn/Video-compression_2026/releases/download/v1/a.exe",
    "https://user:pw@github.com/Blood-Dawn/Video-compression_2026/releases/download/v1/a.exe",
    "https://github.com:8443/Blood-Dawn/Video-compression_2026/releases/download/v1/a.exe",
    "https://github.com/someone-else/Video-compression_2026/releases/download/v1/a.exe",
    "https://github.com/Blood-Dawn/Video-compression_2026/archive/main.zip",
    "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1/",
    "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1/a/b.exe",
    "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1/..%2Fa.exe",
    "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1/a%5Cb.exe",
    "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1/a\b.exe",
    "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/../a.exe",
    "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1/.hidden.exe",
])
def test_untrusted_asset_urls_are_rejected(url):
    assert um._is_trusted_asset_url(url) is False


def test_check_for_update_skips_assets_with_untrusted_links(monkeypatch):
    release = _release("v999.0.0")
    release["assets"][0]["browser_download_url"] = "https://evil.example/SVCS-Setup-999.0.0.exe"
    payload = _releases_payload(release)
    monkeypatch.setattr(um.urllib.request, "urlopen",
                        lambda req, timeout=5: _FakeHTTPResponse(payload))
    result = um.check_for_update(current_version="1.0.0")
    assert result["download_url"] is None
    assert result["checksum_url"].endswith("SHA256SUMS.txt")


def test_download_refuses_an_untrusted_url_without_any_network_call(monkeypatch, tmp_path):
    monkeypatch.setattr(um, "_staging_dir", lambda: tmp_path)
    calls = []
    monkeypatch.setattr(um.urllib.request, "urlopen", lambda *a, **k: calls.append(a))
    um._download_and_verify({"latest_version": "v999.0.0",
                             "download_url": "https://evil.example/x.exe",
                             "checksum_url": None})
    assert calls == []
    assert um.get_status()["phase"] == "error"
    assert list(tmp_path.iterdir()) == []


def test_release_notes_are_plain_short_lines():
    from surveillance.server.services.update_manager import release_notes

    body = "## What's new\n- **HTTPS** pairing with a [QR code](http://x)\n* Search shows the moment\n\nFull Changelog: v1...v2\n```\ncode\n```\n"
    assert release_notes(body) == ["HTTPS pairing with a QR code", "Search shows the moment"]
    assert release_notes(None) == []
    assert len(release_notes("\n".join("- item %d" % i for i in range(20)))) == 6
