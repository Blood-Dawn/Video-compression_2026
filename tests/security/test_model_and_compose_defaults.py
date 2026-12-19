"""
tests/security/test_model_and_compose_defaults.py

Cleanup review S29-005 and S29-001:
  * enhancement model weights come from pinned commits or release tags and
    are only kept when their SHA-256 matches (the .pth files are pickles that
    torch.load runs as code)
  * docker-compose.yml never ships a default dashboard password
"""

import hashlib
import importlib.util
import io
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "download_enhance_models", ROOT / "scripts" / "download_enhance_models.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


dem = _load_script()


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _fake_urlopen(payload: bytes):
    return lambda req, timeout=60: _Resp(payload)


def test_every_model_url_is_pinned_and_hashed():
    for model, files in dem._FILES.items():
        for filename, url, sha, _size in files:
            assert url.startswith("https://"), url
            assert "/master/" not in url and "/main/" not in url, url
            assert re.fullmatch(r"[0-9a-f]{64}", sha), (model, filename)
            assert url.rsplit("/", 1)[1] == filename


def test_a_tampered_download_is_refused_and_not_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(dem.urllib.request, "urlopen", _fake_urlopen(b"evil pickle"))
    dest = tmp_path / "RealESRGAN_x4plus.pth"
    assert dem._download("https://example.invalid/x.pth", dest, "0" * 64, "1 B") is False
    assert not dest.exists()
    assert list(tmp_path.iterdir()) == []


def test_a_matching_download_is_kept(tmp_path, monkeypatch):
    data = b"real weights"
    monkeypatch.setattr(dem.urllib.request, "urlopen", _fake_urlopen(data))
    dest = tmp_path / "ESPCN_x2.pb"
    assert dem._download("https://example.invalid/x.pb", dest,
                         hashlib.sha256(data).hexdigest(), "1 B") is True
    assert dest.read_bytes() == data


def test_an_existing_file_with_the_wrong_hash_is_replaced(tmp_path, monkeypatch):
    good = b"real weights"
    monkeypatch.setattr(dem, "_FILES", {"espcn": [(
        "ESPCN_x2.pb", "https://example.invalid/ESPCN_x2.pb",
        hashlib.sha256(good).hexdigest(), "1 B")]})
    monkeypatch.setattr(dem.urllib.request, "urlopen", _fake_urlopen(good))
    (tmp_path / "ESPCN_x2.pb").write_bytes(b"swapped on disk")
    monkeypatch.setattr("sys.argv", ["x", "espcn", "--dest", str(tmp_path)])
    assert dem.main() == 0
    assert (tmp_path / "ESPCN_x2.pb").read_bytes() == good


def test_compose_has_no_default_dashboard_password():
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if "SVCS_DASHBOARD_PASSWORD:" in ln)
    assert ":-" not in line, "a default password would defeat the auth guard"
    assert ":?" in line
    assert "changeme" not in text
