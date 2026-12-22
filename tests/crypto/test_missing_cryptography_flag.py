"""Importers see a missing cryptography package as unavailable (audit A04-015)."""

import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"

CODE = """
import sys
sys.path.insert(0, {src!r})
sys.modules["cryptography"] = None
from surveillance.crypto import encryption
from surveillance.engine.compression import roi_encoder
from surveillance.server.routes import encryption_bp
print(encryption.is_available(), roi_encoder._CRYPTO_AVAILABLE, encryption_bp._CRYPTO_AVAILABLE)
"""


def test_flags_are_false_when_cryptography_cannot_be_imported():
    out = subprocess.run([sys.executable, "-I", "-c", CODE.format(src=str(SRC))],
                         capture_output=True, text=True)
    assert out.stdout.split() == ["False", "False", "False"], out.stderr
