"""Single loader for the plain-language user vocabulary (config/user_text.yaml).

Never exposes raw internal codes to ordinary users; unknown codes return
'Details unavailable'.
"""

from __future__ import annotations

import logging
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

logger = logging.getLogger(__name__)

USER_TEXT_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "user_text.yaml"
DEFAULT_FALLBACK = "Details unavailable"


@lru_cache(maxsize=1)
def load_user_text() -> Dict[str, Any]:
    if not USER_TEXT_PATH.is_file():
        return {"fallback": DEFAULT_FALLBACK}
    try:
        with open(USER_TEXT_PATH, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return data if isinstance(data, dict) else {"fallback": DEFAULT_FALLBACK}
    except (OSError, yaml.YAMLError) as exc:
        logger.debug("Failed to load user_text.yaml: %s", exc)
        return {"fallback": DEFAULT_FALLBACK}


def _fallback() -> str:
    return str(load_user_text().get("fallback") or DEFAULT_FALLBACK)


def friendly_source_name(source_id: Optional[str], short: bool = False) -> str:
    if not source_id:
        return _fallback()
    key = str(source_id).strip().lower()
    entry = (load_user_text().get("sources") or {}).get(key)
    if isinstance(entry, dict):
        return str(entry.get("short" if short else "label") or entry.get("label") or _fallback())
    if isinstance(entry, str):
        return entry
    return _fallback()


def friendly_source_authority(source_id: Optional[str]) -> str:
    if not source_id:
        return _fallback()
    key = str(source_id).strip().lower()
    entry = (load_user_text().get("sources") or {}).get(key)
    if isinstance(entry, dict) and entry.get("authority"):
        return str(entry["authority"])
    return _fallback()


def friendly_tier(tier_code: Optional[str]) -> str:
    if not tier_code:
        return _fallback()
    key = str(tier_code).strip().upper()
    entry = (load_user_text().get("tiers") or {}).get(key)
    if isinstance(entry, dict) and entry.get("label"):
        return str(entry["label"])
    if isinstance(entry, str):
        return entry
    return _fallback()


def friendly_reason(reason_code: Optional[str]) -> str:
    if not reason_code:
        return ""
    key = str(reason_code).strip()
    reasons = load_user_text().get("reasons") or {}
    entry = reasons.get(key)
    if isinstance(entry, dict) and entry.get("label"):
        return str(entry["label"])
    if isinstance(entry, str):
        return entry
    return _fallback()


def friendly_strength(score: Optional[float]) -> str:
    """Convert numeric score to plain strength band (Exact / Strong / Medium / Weak)."""
    try:
        val = float(score if score is not None else 0.0)
    except (TypeError, ValueError):
        return "Weak"
    if val >= 0.99:
        return "Exact"
    if val >= 0.85:
        return "Strong"
    if val >= 0.65:
        return "Medium"
    return "Weak"


def friendly_entity_type(raw_type: Optional[str]) -> str:
    if not raw_type:
        return "Organisation"
    key = str(raw_type).strip().lower()
    et = load_user_text().get("entity_types") or {}
    return str(et.get(key) or "Organisation")


def friendly_source_status(raw_status: Optional[str]) -> str:
    if not raw_status:
        return "Could not be checked"
    key = str(raw_status).strip().lower()
    st_map = load_user_text().get("source_status") or {}
    return str(st_map.get(key) or "Could not be checked")


def friendly_date(raw_date: Optional[str]) -> str:
    """Format ISO timestamps or YYYY-MM-DD strings as '12 March 2022'."""
    if not raw_date:
        return "Date not stated"
    s = str(raw_date).strip()
    if not s or s.lower() in ("none", "null", "n/a", "unknown", "-0-"):
        return "Date not stated"
    candidates = [
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S UTC",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
        "%d %b %Y",
        "%d %B %Y",
    ]
    cleaned = s.split(".")[0].rstrip("Z") if "T" in s and s.endswith("Z") else s
    for fmt in candidates:
        try:
            dt = datetime.strptime(cleaned, fmt)
            return f"{dt.day} {dt.strftime('%B %Y')}"
        except ValueError:
            continue
    return s


def get_source_map(short: bool = False) -> Dict[str, str]:
    sources = load_user_text().get("sources") or {}
    out: Dict[str, str] = {}
    for sid, entry in sources.items():
        if isinstance(entry, dict):
            out[sid] = str(entry.get("short" if short else "label") or entry.get("label") or _fallback())
        elif isinstance(entry, str):
            out[sid] = entry
    return out


def get_authority_map() -> Dict[str, str]:
    sources = load_user_text().get("sources") or {}
    out: Dict[str, str] = {}
    for sid, entry in sources.items():
        if isinstance(entry, dict) and entry.get("authority"):
            out[sid] = str(entry["authority"])
    return out
