"""Administrator role resolution and tamper-resistance checks (Part D)."""

from __future__ import annotations

import getpass
import os
from pathlib import Path
import stat
from typing import Any, Dict, List, Optional

import yaml


def get_admins_config_path() -> Path:
    env_override = os.environ.get("CC_ADMINS_FILE")
    if env_override:
        return Path(env_override)
    base = Path(__file__).resolve().parent.parent.parent
    return base / "config" / "admins.yaml"


def get_current_windows_user() -> str:
    user = getpass.getuser()
    domain = os.environ.get("USERDOMAIN", "").strip()
    if domain and "\\" not in user:
        return f"{domain}\\{user}"
    return user


def is_file_writable_by_current_user(path: Path) -> bool:
    """Return True if path is writable by the current OS user."""
    if not path.is_file():
        return False
    try:
        mode = path.stat().st_mode
        if bool(mode & stat.S_IWUSR) and os.access(path, os.W_OK):
            return True
    except OSError:
        pass
    return os.access(path, os.W_OK)


def get_admin_status(current_user: Optional[str] = None) -> Dict[str, Any]:
    """
    Resolve whether current_user is an administrator based on config/admins.yaml.
    Disables admin features with a warning if admins.yaml is writable by current user.
    """
    full_user = current_user or get_current_windows_user()
    bare_user = full_user.split("\\")[-1].lower()
    full_low = full_user.lower()

    cfg_path = get_admins_config_path()
    if not cfg_path.is_file():
        return {
            "is_admin": False,
            "user": full_user,
            "warning": "",
            "reason": "admins.yaml absent",
        }

    try:
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        return {
            "is_admin": False,
            "user": full_user,
            "warning": f"Unable to read admins.yaml ({exc}); admin features disabled.",
            "reason": "parse_error",
        }

    admins_raw: List[str] = [
        str(a).strip() for a in (data.get("admins") or []) if str(a).strip()
    ]
    if not admins_raw:
        return {
            "is_admin": False,
            "user": full_user,
            "warning": "",
            "reason": "admins.yaml empty",
        }

    if is_file_writable_by_current_user(cfg_path):
        return {
            "is_admin": False,
            "user": full_user,
            "warning": (
                "Administrator configuration (config/admins.yaml) is writable by the current user; "
                "admin features are disabled."
            ),
            "reason": "writable_config",
        }

    matched = any(
        a.lower() == full_low or a.lower() == bare_user
        for a in admins_raw
    )
    return {
        "is_admin": matched,
        "user": full_user,
        "warning": "",
        "reason": "matched" if matched else "not_in_admins",
    }


def is_current_user_admin() -> bool:
    return bool(get_admin_status().get("is_admin"))
