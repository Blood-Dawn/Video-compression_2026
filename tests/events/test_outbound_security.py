"""Security regressions for the push and webhook outbound guard (audit A04)."""

import ipaddress
import os
import socket
import stat
import sys
import threading
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from surveillance.events import event_webhook, push_notify  # noqa: E402
from surveillance.events import push_config as push_config_mod


def test_overlapping_pins_restore_the_real_resolver():
    real = socket.getaddrinfo
    a_in, b_done, a_may_exit = threading.Event(), threading.Event(), threading.Event()

    def hold_a():
        with push_notify.pin_resolution("ntfy.a.example", [ipaddress.ip_address("10.0.0.5")]):
            a_in.set()
            a_may_exit.wait(5)

    def run_b():
        with push_notify.pin_resolution("ntfy.b.example", [ipaddress.ip_address("10.0.0.6")]):
            pass
        b_done.set()

    ta = threading.Thread(target=hold_a)
    ta.start()
    a_in.wait(5)
    tb = threading.Thread(target=run_b)
    tb.start()
    a_may_exit.set()
    ta.join(5)
    tb.join(5)
    assert b_done.is_set()
    assert socket.getaddrinfo is real


def test_pin_matches_the_fully_qualified_spelling():
    with push_notify.pin_resolution("h.example", [ipaddress.ip_address("10.0.0.5")]):
        out = socket.getaddrinfo("h.example.", 80)
    assert out[0][4][0] == "10.0.0.5"


@pytest.mark.parametrize("value", ["false", "0", 1, None])
def test_push_save_rejects_non_bool_flags(value):
    for key in ("enabled", "on_jobs", "on_events"):
        ok, err, _ = push_notify.save_config({key: value, "topic_url": "http://127.0.0.1:9/x"})
        assert not ok
        assert key in err


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_saved_configs_are_private_without_a_chmod(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "chmod", lambda *a, **k: None)
    monkeypatch.setattr(push_config_mod, "config_path", lambda: tmp_path / "push.json")
    monkeypatch.setattr(event_webhook, "config_path", lambda: tmp_path / "hook.json")
    ok, err, _ = push_notify.save_config({"topic_url": "http://127.0.0.1:9/x", "token": "s3cret"})
    assert ok, err
    ok, err, _ = event_webhook.save_config({"url": "http://127.0.0.1:9/x", "secret": "s3cret"})
    assert ok, err
    for name in ("push.json", "hook.json"):
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600


def test_failed_write_keeps_the_previous_config(monkeypatch, tmp_path):
    path = tmp_path / "push.json"
    monkeypatch.setattr(push_config_mod, "config_path", lambda: path)
    ok, err, _ = push_notify.save_config({"topic_url": "http://127.0.0.1:9/x", "token": "old"})
    assert ok, err

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    ok, _err, _ = push_notify.save_config({"topic_url": "http://127.0.0.1:9/x", "token": "new"})
    assert not ok
    assert push_notify.load_config()["token"] == "old"
    assert list(tmp_path.glob("*.tmp")) == []
