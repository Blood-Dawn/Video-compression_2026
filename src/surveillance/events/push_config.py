"""Loading, validating and saving the push settings.

One reason to change: the settings file.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from surveillance.storage import paths as _paths
from surveillance.storage.private_json import write_private_json
from surveillance.events.outbound_url import is_safe_push_url


CONFIG_FILENAME = "push_config.json"

_config_lock = threading.Lock()

DEFAULT_CONFIG = {
    "enabled": False,
    "topic_url": "",
    "token": "",
    "on_jobs": True,
    "on_events": True,
    "priority": "",          # "" = per-message default (events high, jobs normal)
}

_VALID_PRIORITIES = {"", "min", "low", "default", "high", "urgent"}


def config_path() -> Path:
    """Resolved lazily, not at import, so a test can point it somewhere safe.

    The suite patches THIS function rather than surveillance.storage.paths.state_file: a
    developer with push turned on must not have their own topic notified by
    a test run, and patching the shared paths module would reach further
    than this one file.
    """
    return _paths.state_file(CONFIG_FILENAME)


def load_config() -> dict:
    """The stored push config merged over the defaults. Never raises."""
    cfg = dict(DEFAULT_CONFIG)
    try:
        path = config_path()
        if not path.exists():
            return cfg
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return cfg
    except Exception:  # noqa: BLE001 - an unreadable config means "off"
        return cfg
    cfg["enabled"] = bool(data.get("enabled", False))
    cfg["topic_url"] = str(data.get("topic_url", "") or "").strip()
    cfg["token"] = str(data.get("token", "") or "").strip()
    cfg["on_jobs"] = bool(data.get("on_jobs", True))
    cfg["on_events"] = bool(data.get("on_events", True))
    prio = str(data.get("priority", "") or "").strip().lower()
    cfg["priority"] = prio if prio in _VALID_PRIORITIES else ""
    return cfg


def public_config(cfg: dict = None) -> dict:
    """The config as an API may echo it: the token becomes a boolean."""
    cfg = dict(cfg if cfg is not None else load_config())
    token = cfg.pop("token", "")
    cfg["has_token"] = bool(token)
    return cfg


def save_config(data: dict) -> "tuple[bool, str, dict]":
    """Validate and persist a config. Returns (ok, error, public_config).

    A topic URL is only required when the feature is being turned ON, so an
    operator can clear the switch without also clearing the URL they typed.
    ``token`` is left untouched when the caller omits the key entirely, which
    is how the dashboard re-saves the other fields without having to hold a
    secret it deliberately never received.
    """
    if not isinstance(data, dict):
        return False, "Request body must be a JSON object", public_config()
    for key in ("enabled", "on_jobs", "on_events"):
        # bool("false") is True, so a string would silently turn this on.
        if key in data and not isinstance(data[key], bool):
            return False, f"{key} must be true or false", public_config()
    current = load_config()
    enabled = data.get("enabled", current["enabled"])
    topic_url = str(data.get("topic_url", current["topic_url"]) or "").strip()
    on_jobs = data.get("on_jobs", current["on_jobs"])
    on_events = data.get("on_events", current["on_events"])
    prio = str(data.get("priority", current["priority"]) or "").strip().lower()
    if prio not in _VALID_PRIORITIES:
        return False, f"priority must be one of {sorted(_VALID_PRIORITIES - {''})}", public_config(current)
    if "token" in data:
        token = str(data.get("token") or "").strip()
    elif topic_url != current["topic_url"]:
        # The stored token belongs to the stored URL; never carry it to a new one.
        token = ""
    else:
        token = current["token"]

    if topic_url:
        ok, why = is_safe_push_url(topic_url)
        if not ok:
            return False, why, public_config(current)
    elif enabled:
        return False, "a topic URL is required to turn push on", public_config(current)

    cfg = {"enabled": enabled, "topic_url": topic_url, "token": token,
           "on_jobs": on_jobs, "on_events": on_events, "priority": prio}
    try:
        payload = dict(cfg)
        payload["saved_at"] = time.time()
        with _config_lock:
            write_private_json(config_path(), payload)
    except OSError as exc:
        return False, f"could not save push config: {exc}", public_config(current)
    return True, "", public_config(cfg)
