"""Every Android versionCode ships with an F-Droid changelog (cleanup review S26-003).

fastlane/metadata/android/en-US/changelogs/<versionCode>.txt is what F-Droid
shows as the release notes, and F-Droid cuts them at 500 characters.
"""

import re
from pathlib import Path

ANDROID = Path(__file__).resolve().parents[2] / "mobile" / "android"
CHANGELOGS = ANDROID / "fastlane" / "metadata" / "android" / "en-US" / "changelogs"


def _version_code() -> int:
    text = (ANDROID / "app" / "build.gradle.kts").read_text(encoding="utf-8")
    return int(re.search(r"^\s*versionCode\s*=\s*(\d+)", text, re.M).group(1))


def test_current_version_code_has_a_changelog():
    code = _version_code()
    assert (CHANGELOGS / f"{code}.txt").is_file(), f"add changelogs/{code}.txt"


def test_changelogs_fit_the_fdroid_limit():
    for f in CHANGELOGS.glob("*.txt"):
        assert 0 < len(f.read_text(encoding="utf-8")) <= 500, f.name
