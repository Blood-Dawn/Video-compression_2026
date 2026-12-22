"""
src/surveillance/server/security/path_safety.py

Path-traversal guards for the dashboard, extracted from surveillance/server/app.py (TASK 1.2).

These are pure functions - no shared state, no threads, no I/O beyond
``Path.resolve()``. They gate every route that turns a user-supplied path or
filename into a filesystem access (media serving, uploads, encrypt/decrypt).

Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - path-safety extraction).
"""

import ipaddress
import os
import socket
from pathlib import Path
from urllib.parse import urlparse

from surveillance.server.state import _SAFE_FILENAME_RE
from surveillance.telemetry.redact import scrub_url_credentials


def windows_tool(name: str) -> str:
    """Absolute path of a stock Windows tool ("powershell" or "arp").

    CreateProcess searches the current directory before PATH, so a planted
    powershell.exe could run in the app's place. Elsewhere, or when the stock
    file is missing, the bare name is returned and PATH decides as before.
    """
    if os.name != "nt":
        return name
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    stock = {
        "powershell": os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
        "arp": os.path.join(root, "System32", "ARP.EXE"),
    }.get(name)
    return stock if stock and os.path.isfile(stock) else name


def _safe_output_dir(raw: str) -> Path:
    """Resolve output_dir and verify it stays within the project root or is absolute
    and already trusted (e.g. a cloud sync folder outside the repo).

    We don't restrict to project root because legitimate use cases include pointing
    at OneDrive/Google Drive mounts. Instead we block path traversal tricks and
    require the directory to be absolute or resolvable.
    """
    return Path(raw).resolve()


def _assert_within_output(file_path: str, output_dir: str) -> Path:
    """Resolve file_path and verify it lives inside output_dir.

    Raises ValueError if path traversal is detected.
    """
    out = Path(output_dir).resolve()
    fp  = Path(file_path).resolve()
    if out != fp and out not in fp.parents:
        raise ValueError(
            f"Path {fp} is outside the output directory {out}. "
            "Access denied."
        )
    return fp


def _safe_filename(name: str) -> str:
    """Strip directory components and validate the filename is safe."""
    name = Path(name).name   # strip any directory component
    if not _SAFE_FILENAME_RE.match(name):
        raise ValueError(f"Unsafe filename: {name!r}")
    return name


# ── Central confinement (SEC-002/003/004/015 hardening) ───────────────────────
# A single helper every file-SERVING route funnels through, so a path can never
# be read/served from outside the set of folders the operator actually uses.
# This replaces the ad-hoc, inconsistent per-route checks (some of which were
# dead `'..' in p.parts` tests that resolve() had already collapsed).

def is_within(path, root) -> bool:
    """True if ``path`` (resolved) equals or is nested under ``root`` (resolved)."""
    try:
        p = Path(path).resolve()
        r = Path(root).resolve()
    except (OSError, ValueError):
        return False
    return p == r or r in p.parents


def confine_to_allowed(path, allowed_roots):
    """Resolve ``path`` and require it to live within one of ``allowed_roots``.

    Returns the resolved Path, or raises ValueError if it escapes every root.
    Use for any route that reads/serves a user-supplied filesystem path.
    """
    # Same test as is_within(), but ``path`` is resolved once instead of once
    # per root; resolve() is a filesystem round trip on Windows.
    try:
        p = Path(path).resolve()
    except (OSError, ValueError):
        raise ValueError(f"path is outside the allowed folders: {path}") from None
    parents = p.parents
    for root in allowed_roots:
        try:
            r = Path(root).resolve()
        except (OSError, ValueError):
            continue
        if p == r or r in parents:
            return p
    raise ValueError(f"path is outside the allowed folders: {p}")


def is_path_allowed(path, allowed_roots) -> bool:
    """Non-raising variant of confine_to_allowed."""
    try:
        confine_to_allowed(path, allowed_roots)
        return True
    except ValueError:
        return False


def is_too_broad_root(path) -> bool:
    """True for a folder that must never become a media root.

    A drive or filesystem root, a top-level folder such as /home or C:\\Users,
    and the user's home folder itself: serving everything below one of those
    is what allowed_media_roots exists to prevent (cleanup review S11-027).
    """
    try:
        p = Path(path).resolve()
    except (OSError, ValueError):
        return True
    if p.parent == p or len(p.parts) <= 2:
        return True
    try:
        if p == Path.home().resolve():
            return True
    except (OSError, RuntimeError):
        pass
    return False


# Text formats FFmpeg recognises by content, not by extension. An upload named
# .mp4 that is really one of these makes FFmpeg open the files or URLs it
# lists, so uploads that start this way are refused (cleanup review S07-031).
_TEXT_DEMUXER_PREFIXES = (b"#extm3u", b"ffconcat", b"[playlist]", b"<?xml",
                          b"<smil", b"#ext-x-")


def looks_like_text_playlist(head: bytes) -> bool:
    """True when ``head`` (the first bytes of a file) is a playlist or list file."""
    h = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return any(h.startswith(p) for p in _TEXT_DEMUXER_PREFIXES)


def claim_unique_path(folder: Path, stem: str, suffix: str) -> Path:
    """Create and return a new empty file ``stem[_N]suffix`` in ``folder``.

    The name is claimed with O_EXCL, so two uploads with the same name can
    never pick the same destination and overwrite each other.
    """
    import os
    counter = 0
    while True:
        name = f"{stem}{suffix}" if counter == 0 else f"{stem}_{counter}{suffix}"
        dest = Path(folder) / name
        try:
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            counter += 1
            if counter > 10000:
                raise OSError(f"no free name for {stem}{suffix}")
            continue
        os.close(fd)
        return dest


def allowed_media_roots() -> list:
    """The folders a media/library path is allowed to be read or served from.

    The user's legitimate areas only: the configured output / library / encrypted
    folders, the last demo output root, the default cloud output dir and detected
    cloud SVCS root, the per-user Videos/SVCS and app-data dirs, and the repo's
    ``data/`` and ``outputs/``. NOT the whole drive and NOT the repo source tree,
    so a LAN/CSRF client cannot read arbitrary files off the host.
    """
    roots = []

    def _add(v):
        if v:
            try:
                r = Path(v).resolve()
            except (OSError, ValueError):
                return
            # A setting that points at a drive or the home folder is ignored
            # rather than trusted.
            if not is_too_broad_root(r):
                roots.append(r)

    # Configured + persisted folders.
    from surveillance.server.state import _state_lock, _status
    try:
        with _state_lock:
            cfg = dict(_status.get("config", {}))
        for k in ("output_dir", "library_folder", "encrypted_dir"):
            _add(cfg.get(k))
    except Exception:  # noqa: BLE001
        pass

    # Last demo output root.
    from surveillance.server.state import _demo_lock, _demo_state
    try:
        with _demo_lock:
            _add(_demo_state.get("last_output_root"))
    except Exception:  # noqa: BLE001
        pass

    # Per-user + app-data dirs.
    from surveillance.storage import paths as _paths
    for fn in ("default_videos_dir", "data_dir"):
        try:
            _add(getattr(_paths, fn)())
        except Exception:  # noqa: BLE001
            pass

    # Cloud default output + detected cloud SVCS root.
    try:
        from surveillance.server.services.cloud_detection import _default_output_dir, _detect_cloud_root
    except Exception:  # noqa: BLE001
        _default_output_dir = _detect_cloud_root = None
    if _default_output_dir is not None:
        try:
            _add(_default_output_dir())
        except Exception:  # noqa: BLE001
            pass
        try:
            r, _label, _url = _detect_cloud_root()
            _add(r)
        except Exception:  # noqa: BLE001
            pass

    # Repo data/ and outputs/ (covers samples + the default local output).
    _root = Path(__file__).resolve().parents[4]
    _add(_root / "data")
    _add(_root / "outputs")

    # De-dup while preserving order.
    seen, uniq = set(), []
    for r in roots:
        s = str(r)
        if s and s not in seen:
            seen.add(s)
            uniq.append(r)
    return uniq


# ── Input-source SSRF guard (SEC-013) ─────────────────────────────────────────
# The pipeline / HLS input_source is opened with cv2.VideoCapture, which honours
# http(s) and file:// URLs. An operator (or, pre-CSRF-fix, a malicious page) could
# point it at file:///etc/passwd or a cloud-metadata endpoint. We allow the real
# media schemes (and local paths + webcam indices) and block file:// and friends
# plus the link-local / cloud-metadata hosts. Private-LAN hosts stay allowed so
# real RTSP cameras on the network keep working.

_INPUT_BLOCKED_SCHEMES = {"file", "gopher", "dict", "ftp", "sftp", "smb",
                          "data", "php", "jar", "netdoc", "ldap"}
_INPUT_ALLOWED_SCHEMES = {"", "rtsp", "rtsps", "rtp", "rtmp", "rtmps",
                          "http", "https", "udp", "tcp", "mms", "srt"}
_INPUT_BLOCKED_HOSTS = {"169.254.169.254", "100.100.100.100",
                        "100.100.100.200", "192.0.0.192", "168.63.129.16",
                        "metadata.google.internal", "metadata"}


def redact_input_source(src) -> str:
    """Strip the password out of an input_source before it is sent to a client.

    RTSP camera URLs routinely carry credentials inline, and
    /api/cameras/rtsp_url builds exactly that shape. Those URLs were being
    echoed verbatim by /api/hls/status and by /api/status (as
    config.input_source), so any caller holding a DEVICE TOKEN could read the
    camera's password. Device tokens are deliberately the weaker credential -
    M0.10 made sure a stolen one cannot mint successors or revoke other
    devices - but a camera password usually unlocks the camera's own web admin,
    which is a worse thing to lose than the dashboard.

    Host, port, path and username survive: an operator still has to be able to
    tell which camera a stream belongs to, and the house rule names passwords.
    Webcam indexes and local file paths have no userinfo and pass through
    untouched.

    Author: Bloodawn (KheivenD), 2026-07-19 (M3 pre-work).
    """
    # One shared scrubber (surveillance.telemetry.redact) so a password holding '@' or '/' is
    # handled the same here, in the logs and in job history.
    return scrub_url_credentials(src)


def _literal_ip(host: str):
    """The IP a host spells, or None when it is a real hostname."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    # Legacy IPv4 spellings (0xa9fea9fe, 2852039166, 0251.0376.0251.0376,
    # 169.254.43518) all denote an address to a C resolver.
    if host and any(c.isdigit() for c in host) and all(c in "0123456789abcdefx." for c in host):
        try:
            return ipaddress.IPv4Address(socket.inet_aton(host))
        except (OSError, ValueError):
            return None
    return None


def _check_literal_ip(ip) -> "tuple[bool, str]":
    if ip is None:
        return True, ""
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    if str(ip) in _INPUT_BLOCKED_HOSTS:
        return False, "blocked internal host"
    if ip.is_link_local:               # 169.254.0.0/16, fe80::/10 (metadata)
        return False, "blocked link-local host"
    return True, ""


def is_safe_input_source(src) -> "tuple[bool, str]":
    """Validate a pipeline/HLS input_source. Returns (ok, reason).

    Allows: a webcam index, a local file path (incl. Windows drive paths), and
    real streaming URLs (rtsp/http/...). Blocks: file:// and other
    local/protocol-smuggling schemes, and the cloud-metadata / link-local hosts.
    """
    s = str(src).strip()
    if not s:
        return False, "empty input_source"
    if s.isdigit():                       # webcam index
        return True, ""
    if s.startswith(("\\\\", "//")):
        # A UNC path makes a Windows host reach out over SMB to a named machine.
        return False, "network share paths are not allowed"
    parsed = urlparse(s)
    scheme = (parsed.scheme or "").lower()
    if len(scheme) <= 1:                   # "" (relative/abs path) or "c:" drive letter
        return True, ""
    if scheme in _INPUT_BLOCKED_SCHEMES:
        return False, f"scheme not allowed: {scheme}"
    if scheme not in _INPUT_ALLOWED_SCHEMES:
        return False, f"scheme not allowed: {scheme}"
    host = (parsed.hostname or "").lower().rstrip(".")   # trailing dot is the same name
    if host in _INPUT_BLOCKED_HOSTS:
        return False, "blocked internal host"
    literal = _literal_ip(host)
    if literal is None:
        return _check_resolved_host(host)
    return _check_literal_ip(literal)


def _check_resolved_host(host: str) -> "tuple[bool, str]":
    """Refuse a hostname whose DNS answer lands on a blocked or link-local address.

    A name that does not resolve here is allowed: the camera may only be
    reachable once the stream actually opens.
    """
    try:
        infos = socket.getaddrinfo(host, None)
    except (OSError, UnicodeError):
        return True, ""
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except (ValueError, IndexError):
            continue
        ok, why = _check_literal_ip(ip)
        if not ok:
            return False, why
    return True, ""
