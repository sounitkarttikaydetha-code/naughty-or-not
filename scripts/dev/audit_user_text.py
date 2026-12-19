"""Audit user-facing text for internal codes, technical jargon, and broken strings.

Outputs reviews/user_text_audit.xlsx with columns:
  screen, element, text_found, rule, suggested_wording
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Dict, List, Tuple

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[2]
OUT_XLSX = ROOT / "reviews" / "user_text_audit.xlsx"

AUDIT_FILES: List[Tuple[str, Path]] = [
    ("Main UI (app.py)", ROOT / "app" / "app.py"),
    ("Ownership tab (ui.py)", ROOT / "modules" / "ownership" / "ui.py"),
    ("Report generator (generator.py)", ROOT / "modules" / "reporting" / "generator.py"),
    ("Vocabulary (user_text.yaml)", ROOT / "config" / "user_text.yaml"),
    ("Desktop launcher", ROOT / "app" / "desktop_launcher.py"),
]

RULES: List[Tuple[str, re.Pattern[str], str]] = [
    (
        "internal_source_id",
        re.compile(r"\b(us_ofac|us_csl|uk_csl|eu_csl|un_csl|in_mha_first_schedule|in_mha_fourth_schedule|in_mha_unlawful_assoc|bis_aircraft|fatf_jurisdictions)\b"),
        "Use friendly_source_name() from config/user_text.yaml",
    ),
    (
        "internal_reason_code",
        re.compile(r"\b(score_and_core_name|phonetic_weak|alias_only_match|generic_word_overlap_only|type_mismatch|id_match|core_name_reverse)\b"),
        "Use friendly_reason() from config/user_text.yaml",
    ),
    (
        "internal_tier_code",
        re.compile(r"\b(POTENTIAL_MATCH|POSSIBLE_MATCH_REVIEW|BELOW_THRESHOLD|NO_MATCH|NOT_CHECKED)\b"),
        "Use friendly_tier() from config/user_text.yaml",
    ),
    (
        "data_format_word",
        re.compile(r"\b(JSON|XML|CSV|YAML|SQLite|FTS|SHA-256|regex|API|schema|FtM|UUID|Traceback)\b"),
        "Move to Technical details (for IT) or reword plainly",
    ),
    (
        "broken_text",
        re.compile(r"(\[object Object\]|&amp;|\bNaN\b|\bnull\b|\b0\.\d{6,}\b)"),
        "Format cleanly for ordinary readers",
    ),
]


def _extract_user_strings(path: Path) -> List[Tuple[int, str]]:
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="ignore")
    if path.suffix != ".py":
        return [(i + 1, ln.strip()) for i, ln in enumerate(text.splitlines()) if ln.strip()]
    out: List[Tuple[int, str]] = []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return out
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in ("markdown", "write", "caption", "info", "warning", "error", "success", "title", "header", "subheader", "button"):
                for arg in node.args[:1]:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        out.append((getattr(node, "lineno", 0), arg.value))
    return out


def run_audit() -> Dict[str, int]:
    wb = Workbook()
    ws = wb.active
    ws.title = "User Text Audit"
    ws.append(["Screen", "Line / Element", "Text Found", "Rule", "Suggested Wording"])

    counts: Dict[str, int] = {}
    for screen, path in AUDIT_FILES:
        # Skip vocabulary mapping file keys themselves (only check values)
        if path.name == "user_text.yaml":
            continue
        for lineno, s in _extract_user_strings(path):
            snippet = s.replace("\n", " ").strip()[:240]
            for rule_name, pat, suggestion in RULES:
                m = pat.search(snippet)
                if m:
                    ws.append([screen, f"{path.name}:{lineno}", f"[{m.group(0)}] {snippet}", rule_name, suggestion])
                    counts[rule_name] = counts.get(rule_name, 0) + 1

    OUT_XLSX.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT_XLSX)
    return counts


if __name__ == "__main__":
    c = run_audit()
    print(f"Wrote {OUT_XLSX} | findings by rule: {c}")
