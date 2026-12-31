"""
The plate reader models a user can choose between, and which one is chosen.

"general" is the public multi-country model and the default. "rodosol" was
trained on Brazilian plates (credit and terms: models/rodosol/NOTICE.md). It
reads those much better and United States plates worse, so it is opt in.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from surveillance.engine.enhancement.enhancer import _DEFAULT_MODELS_DIR
from surveillance.storage.paths import state_file

log = logging.getLogger(__name__)

GENERAL = "general"
RODOSOL = "rodosol"
CHOICES = (GENERAL, RODOSOL)
CREDIT = ("Trained on RodoSol-ALPR: Laroca, Cardoso, Lucio, Estevam and Menotti, "
          "VISAPP 2022. Non-commercial use.")

_SETTINGS_FILE = "plate_reader.json"
_RODOSOL_FILES = ("rodosol_s_v2.onnx", "rodosol_s_v2_plate_config.yaml")


def rodosol_files() -> tuple[Path, Path] | None:
    """The trained model and its plate config, when both are installed."""
    model, config = (_DEFAULT_MODELS_DIR / RODOSOL / name for name in _RODOSOL_FILES)
    return (model, config) if model.is_file() and config.is_file() else None


def selected() -> str:
    """The saved choice, or the default when nothing valid is saved."""
    try:
        saved = json.loads(state_file(_SETTINGS_FILE).read_text(encoding="utf-8"))["model"]
    except (OSError, ValueError, KeyError, TypeError):
        return GENERAL
    return saved if saved in CHOICES else GENERAL


def select(choice: str) -> None:
    """Save the choice. Readers built afterwards use it."""
    if choice not in CHOICES:
        raise ValueError(f"unknown plate model: {choice!r}")
    state_file(_SETTINGS_FILE).write_text(json.dumps({"model": choice}), encoding="utf-8")


def chosen_files() -> tuple[Path, Path] | None:
    """Files for a choice other than the default, or None to use the default."""
    if selected() != RODOSOL:
        return None
    files = rodosol_files()
    if files is None:
        log.warning("The Brazilian plate model is selected but not installed; "
                    "using the general one.")
    return files
