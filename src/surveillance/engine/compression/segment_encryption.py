"""
Encrypting a finished segment file.

One reason to change: how recordings are encrypted.
"""

import logging
from pathlib import Path

# Encryption is imported in a try block so the encoder still works
# on machines where the `cryptography` package is not installed.
try:
    from surveillance.crypto.encryption import encrypt_file as _encrypt_file
    from surveillance.crypto.encryption import is_available as _crypto_installed
    _CRYPTO_AVAILABLE = _crypto_installed()
except ImportError:
    _CRYPTO_AVAILABLE = False


log = logging.getLogger("surveillance.engine.compression.roi_encoder")


def encrypt_segment(output_path: Path, password, key_file) -> Path | None:
    """AES-encrypt the finished segment; None means it stays plaintext.

    Runs after the audio mux so the final .mp4 is what gets locked, and
    encrypt_file deletes the plaintext. Every failure keeps the plaintext
    (never lose footage); the caller counts it.
    """
    if not _CRYPTO_AVAILABLE:
        log.warning(
            "encrypt=True but the `cryptography` package is not installed. "
            "Segment %s will not be encrypted. "
            "Install it with: pip install cryptography",
            output_path.name,
        )
        return None

    raw_key: bytes | None = None
    if key_file:
        try:
            with open(key_file, "rb") as kf:
                raw_key = kf.read()
        except OSError as exc:
            log.warning(
                "Could not read key file %s: %s. Segment will not be encrypted.",
                key_file, exc,
            )

    if password is None and raw_key is None:
        log.warning(
            "encrypt=True but neither password nor valid key file provided. "
            "Segment %s will not be encrypted.",
            output_path.name,
        )
        return None

    try:
        enc_path = _encrypt_file(
            output_path,
            password=password,
            key=raw_key,
            delete_original=True,
        )
    except Exception as exc:  # any crypto/IO failure: keep the plaintext
        log.warning(
            "Encryption failed for %s: %s. Keeping plaintext output.",
            output_path.name, exc,
        )
        return None
    log.info("Encrypted segment -> %s", enc_path.name)
    return enc_path
