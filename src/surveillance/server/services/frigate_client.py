"""
The few Frigate HTTP calls SVCS needs, on the standard library.

Frigate's port 5000 needs no login and is meant for the internal network. Port
8971 wants a username and password; the login sets a cookie that is kept here.
"""
from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

_TIMEOUT = 60
_CHUNK = 1 << 20
MAX_CLIP_BYTES = 4 * 1024 ** 3


class FrigateError(Exception):
    """A request Frigate refused or never answered. ``status`` is 0 when unreachable."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class FrigateClient:
    def __init__(self, url: str, user: str = "", password: str = "", verify_tls: bool = True):
        url = url.strip().rstrip("/")
        if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
            raise ValueError("the Frigate address must start with http:// or https://")
        self.url = url
        self._user, self._password = user, password
        context = ssl.create_default_context()
        if not verify_tls:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context),
            urllib.request.HTTPCookieProcessor(CookieJar()))

    def _open(self, path: str, body: dict | None = None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data=data)
        if data is not None:
            request.add_header("Content-Type", "application/json")
            request.add_header("X-CSRF-TOKEN", "1")
        return self._opener.open(request, timeout=_TIMEOUT)

    def _get(self, path: str):
        """Open ``path``, logging in once if Frigate asks for it."""
        try:
            try:
                return self._open(path)
            except urllib.error.HTTPError as exc:
                if exc.code != 401 or not self._user:
                    raise
                self._open("/api/login", {"user": self._user,
                                          "password": self._password}).close()
                return self._open(path)
        except urllib.error.HTTPError as exc:
            raise FrigateError(f"Frigate answered {exc.code} for {path.split('?')[0]}",
                               exc.code) from None
        except (urllib.error.URLError, OSError) as exc:
            raise FrigateError(f"Frigate is not reachable at {self.url}: {exc}") from None

    def json(self, path: str, **query):
        query = {key: value for key, value in query.items() if value not in (None, "")}
        if query:
            path = f"{path}?{urllib.parse.urlencode(query)}"
        with self._get(path) as response:
            try:
                return json.load(response)
            except (ValueError, OSError) as exc:
                raise FrigateError(f"Unreadable answer from Frigate: {exc}") from None

    def download(self, path: str, dest: Path) -> int:
        """Save ``path`` to ``dest``. A half finished file never gets that name."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        size = 0
        try:
            with self._get(path) as response, open(part, "wb") as out:
                while chunk := response.read(_CHUNK):
                    size += len(chunk)
                    if size > MAX_CLIP_BYTES:
                        raise FrigateError("The clip is larger than 4 GB")
                    out.write(chunk)
            if not size:
                raise FrigateError("Frigate sent an empty clip")
            os.replace(part, dest)
        except OSError as exc:
            raise FrigateError(f"Could not save {dest.name}: {exc}") from None
        finally:
            part.unlink(missing_ok=True)
        return size
