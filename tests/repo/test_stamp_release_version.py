"""stamp_release_version.py keeps the three version files in step (issue #20)."""

import importlib.util
import shutil
from pathlib import Path

import pytest

from surveillance.telemetry.version import is_newer, parse_version

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "stamp_release_version", ROOT / "scripts" / "release" / "stamp_release_version.py"
)
stamp_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stamp_mod)


@pytest.fixture
def tree(tmp_path):
    for rel in ("pyproject.toml", "installer/svcs.iss", "installer/Install-SVCS.ps1", "uv.lock",
                "src/surveillance/telemetry/version.py"):
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, dest)
    return tmp_path


def test_spellings_for_beta_tag():
    assert stamp_mod.spellings("v2.2.4-beta") == {"tag": "2.2.4-beta", "pep440": "2.2.4b0"}


def test_spellings_for_dev_and_final():
    assert stamp_mod.spellings("2.2.5.dev0") == {"tag": "2.2.5.dev0", "pep440": "2.2.5.dev0"}
    assert stamp_mod.spellings("v3.0.0") == {"tag": "3.0.0", "pep440": "3.0.0"}


def test_rejects_unknown_shape():
    with pytest.raises(ValueError):
        stamp_mod.spellings("release-candidate-final")


def test_stamp_rewrites_every_version_file(tree):
    changed = stamp_mod.stamp("v9.8.7-beta", root=tree)
    assert sorted(changed) == [
        "installer/Install-SVCS.ps1",
        "installer/svcs.iss",
        "pyproject.toml",
        "src/surveillance/telemetry/version.py",
        "uv.lock",
    ]
    ps1 = (tree / "installer/Install-SVCS.ps1").read_text(encoding="utf-8")
    assert "$Tag = 'v9.8.7-beta'" in ps1
    assert "$Version = '9.8.7-beta'" in ps1
    assert 'name = "video-compression"\nversion = "9.8.7b0"' in (tree / "uv.lock").read_text(encoding="utf-8")
    assert 'version = "9.8.7b0"' in (tree / "pyproject.toml").read_text(encoding="utf-8")
    assert '"9.8.7-beta"' in (tree / "installer/svcs.iss").read_text(encoding="utf-8")
    assert 'APP_VERSION = "9.8.7-beta"' in (tree / "src/surveillance/telemetry/version.py").read_text(encoding="utf-8")


def test_check_mode_changes_nothing(tree):
    before = (tree / "pyproject.toml").read_bytes()
    assert stamp_mod.stamp("v9.8.7-beta", root=tree, check=True)
    assert (tree / "pyproject.toml").read_bytes() == before


def test_stamping_is_idempotent(tree):
    stamp_mod.stamp("v9.8.7-beta", root=tree)
    assert stamp_mod.stamp("v9.8.7-beta", root=tree) == []


def test_stamped_build_does_not_offer_its_own_tag():
    """The bug in #20: a build stamped with its tag must not see that tag as newer."""
    assert not is_newer("v2.2.4-beta", current="2.2.4-beta")
    assert is_newer("v2.2.4-beta", current="2.2.4.dev0")


@pytest.mark.parametrize("raw", ["v3.0.0", "v2.2.4-beta", "2.2.5.dev0", "4.0.0rc2", "1.2.3-alpha1"])
def test_every_stamped_spelling_is_readable_by_the_app(raw):
    """The script has its own version pattern, so tie it to the app's parser."""
    spelled = stamp_mod.spellings(raw)
    assert parse_version(spelled["tag"]) == parse_version(spelled["pep440"]) == parse_version(raw)
