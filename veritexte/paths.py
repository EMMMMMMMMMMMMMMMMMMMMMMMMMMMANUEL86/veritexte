"""Dossier des données (base de comparaison, modèles, fichiers envoyés)."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def default_data_dir() -> Path:
    """VERITEXTE_DATA_DIR, sinon %LOCALAPPDATA%\\VeriTexte sous Windows, ~/.veritexte ailleurs.

    Sous Windows, les données (dont ~800 Mo de modèles) vont dans le profil local,
    qui n'est pas synchronisé entre machines comme le profil itinérant.
    """
    env = os.environ.get("VERITEXTE_DATA_DIR")
    if env:
        return Path(env)
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "VeriTexte"
    return Path.home() / ".veritexte"
