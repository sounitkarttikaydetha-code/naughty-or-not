"""Pure presentation helpers for the Streamlit thin client (zero business logic)."""
import html
from pathlib import Path
from typing import Any, Dict
import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent

DISPLAY_SIZE_SCALES = {
    "Small": 0.90,
    "Medium": 1.00,
    "Large": 1.15,
    "Extra large": 1.30,
}

_REASON_LABELS = {
    "score_and_core_name": "High name similarity & core name match",
    "core_name": "Core name match",
    "exact_alias": "Exact alias match",
    "id_match": "Exact identifier match",
    "name_dob_nat_match": "Name + DOB + Nationality match",
    "phonetic": "Sound-alike (phonetic) match",
    "phonetic_match": "Sound-alike (phonetic) match",
    "transliteration_match": "Transliteration match",
    "conflict_downgrade_1": "Downgraded: 1 secondary identifier conflict",
    "conflict_downgrade_2": "Downgraded: 2 secondary identifier conflicts",
    "person_subset": "Partial person name match",
    "mha_core_match": "India MHA core name match",
    "mha_partial": "India MHA partial name match",
    "none": "No match",
}


def load_branding() -> Dict[str, str]:
    cfg_path = PROJECT_ROOT / "config" / "branding.yaml"
    data: Dict[str, Any] = {}
    if cfg_path.is_file():
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    return {
        "app_name": str(data.get("app_name") or "Clearance Check"),
        "app_subtitle": str(data.get("app_subtitle") or "Sanctions, Export-Control & Aviation Screening"),
        "main_title": str(data.get("main_title") or "Sanction checK"),
        "short_name": str(data.get("short_name") or "ClearanceCheck"),
        "version_label": str(data.get("version_label") or "v1.2.12"),
        "codename": "Naughty or not",
    }


def translate_reason_label(code: Any) -> str:
    s = str(code or "none").strip()
    if s in _REASON_LABELS:
        return _REASON_LABELS[s]
    return s.replace("_", " ").capitalize()


def format_programs_label(program: Any) -> str:
    if not program:
        return "—"
    if isinstance(program, list):
        return ", ".join(str(p) for p in program if p) or "—"
    return str(program)


def render_status_chip(tier: str) -> str:
    t = str(tier or "NO_MATCH").upper()
    mapping = {
        "POTENTIAL_MATCH": ("🔴", "LIKELY", "chip-likely"),
        "LIKELY": ("🔴", "LIKELY", "chip-likely"),
        "POSSIBLE_MATCH_REVIEW": ("🟠", "POSSIBLE", "chip-possible"),
        "POSSIBLE": ("🟠", "POSSIBLE", "chip-possible"),
        "BELOW_THRESHOLD": ("ℹ️", "INFO", "chip-info"),
        "INFO": ("ℹ️", "INFO", "chip-info"),
        "NO_MATCH": ("✅", "CLEAR", "chip-clear"),
        "CLEAR": ("✅", "CLEAR", "chip-clear"),
        "NOT_CHECKED": ("⚪", "NOT CHECKED", "chip-not-checked"),
        "FAILED": ("⚪", "NOT CHECKED", "chip-not-checked"),
        "SAFETY": ("✈️", "SAFETY", "chip-safety"),
        "EXPORT_CONTROL": ("📦", "EXPORT CONTROL", "chip-export"),
        "SOUNDS_LIKE": ("🟠", "SOUNDS LIKE", "chip-possible"),
    }
    sym, word, cls = mapping.get(t, ("ℹ️", html.escape(t), "chip-info"))
    return f'<span class="status-chip {cls}">{sym} {word}</span>'
