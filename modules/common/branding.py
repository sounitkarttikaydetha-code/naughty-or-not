"""
Branding configuration helper for Clearance Check.
Single source of truth loaded from config/branding.yaml.
"""

from pathlib import Path
from typing import Any, Dict
import logging
import yaml

import sys

BRANDING_YAML = Path(__file__).resolve().parent.parent.parent / "config" / "branding.yaml"


def _read_version_file() -> str:
    """Read single-source-of-truth VERSION file (bundled or repo root)."""
    candidates = [
        Path(__file__).resolve().parent.parent.parent / "VERSION",
        Path(getattr(sys, "_MEIPASS", "")) / "VERSION" if getattr(sys, "_MEIPASS", None) else None,
        Path(sys.executable).resolve().parent / "VERSION" if getattr(sys, "frozen", False) else None,
    ]
    for p in candidates:
        if p and p.is_file():
            try:
                val = p.read_text(encoding="utf-8").strip()
                if val:
                    return val
            except OSError:
                pass
    return ""


_defaults = {
    "app_name": "Niti",
    "app_subtitle": "Sanctions, Export-Control & Aviation Screening",
    "main_title": "Sanction checK",
    "short_name": "Niti",
    "legacy_name": "Clearance Check",
    "version_label": "v1.2.17",
}


def load_branding() -> Dict[str, str]:
    merged = dict(_defaults)
    if BRANDING_YAML.is_file():
        try:
            with open(BRANDING_YAML, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            merged.update(data)
        except (OSError, yaml.YAMLError) as exc:
            logging.getLogger(__name__).debug("Branding config fallback to defaults: %s", exc)
    vf = _read_version_file()
    if vf:
        merged["version_label"] = vf
    return merged


_branding = load_branding()

APP_NAME: str = _branding["app_name"]
APP_SUBTITLE: str = _branding["app_subtitle"]
MAIN_TITLE: str = _branding["main_title"]
SHORT_NAME: str = _branding["short_name"]
LEGACY_NAME: str = _branding.get("legacy_name", "Clearance Check")
VERSION_LABEL: str = _branding["version_label"]
CODENAME: str = "Naughty or not"

EASTER_EGG_SIGNATURE: str = (
    "You actually scrolled all the way down here? Gotcha. Now smile for the camera. 📸. "
    "The developer got bored, you got curious and now we're even. Now go screen something. 🕵️ "
    "— Naughty or not, a brainchild of Sounit Karttikay "
    "(and the blood, sweat and tokens of Antigravity and Opus, no AIs were sanctioned in the making of this tool)"
)
