"""
Install-time Optional Components Configuration (T14 Section 3).
Reads install_options.json from the application install directory (or CLEARANCE_INSTALL_OPTIONS env).
Defaults to opensanctions_enabled = False when absent or unreadable.
"""
import json
import logging
import os
from pathlib import Path
import sys
from typing import Any, Dict


def get_install_options_path() -> Path:
    env_override = os.environ.get("CLEARANCE_INSTALL_OPTIONS")
    if env_override:
        return Path(env_override)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "install_options.json"
    return Path(__file__).resolve().parent.parent.parent / "install_options.json"


def load_install_options() -> Dict[str, Any]:
    path = get_install_options_path()
    if not path.is_file():
        return {"opensanctions_enabled": False}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError) as exc:
        logging.getLogger(__name__).debug("Install options fallback to defaults: %s", exc)
    return {"opensanctions_enabled": False}


def is_opensanctions_enabled() -> bool:
    return bool(load_install_options().get("opensanctions_enabled", False))


def require_opensanctions_enabled() -> None:
    if not is_opensanctions_enabled():
        raise RuntimeError(
            "OpenSanctions optional component is disabled (not chosen during setup)."
        )
