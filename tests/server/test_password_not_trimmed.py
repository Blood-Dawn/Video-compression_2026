"""Passphrases keep their leading and trailing spaces in every UI path."""
import re
from pathlib import Path

JS = Path(__file__).resolve().parents[2] / "src/surveillance/server/web/static/js"
TRIMMED_PASSWORD = re.compile(r"password[^\n]{0,80}\.value\.trim\(\)", re.IGNORECASE)


def test_no_password_field_value_is_trimmed():
    offenders = [
        f"{path.name}:{n}"
        for path in sorted(JS.glob("*.js"))
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if TRIMMED_PASSWORD.search(line)
    ]
    assert not offenders, offenders
