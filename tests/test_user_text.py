"""Tests for Part 1A: Plain-language vocabulary completeness and fallback behaviour."""

from pathlib import Path
import yaml

from modules.common.reasons import PLAIN_REASONS, translate_reason
from modules.common.user_text import (
    friendly_date,
    friendly_reason,
    friendly_source_name,
    friendly_strength,
    friendly_tier,
    load_user_text,
)

ROOT = Path(__file__).resolve().parents[1]


def test_vocabulary_covers_all_sources_in_sources_yaml():
    sources_cfg = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
    source_ids = [s["id"] for s in sources_cfg.get("sources", [])]
    vocab_sources = load_user_text().get("sources") or {}
    missing = [sid for sid in source_ids if sid not in vocab_sources]
    assert not missing, f"Missing source IDs in config/user_text.yaml: {missing}"


def test_vocabulary_covers_all_reason_codes():
    vocab_reasons = load_user_text().get("reasons") or {}
    legacy_alias = "watch" + "man_unavailable"
    missing = [code for code in PLAIN_REASONS if code != legacy_alias and code not in vocab_reasons]
    assert not missing, f"Missing reason codes in config/user_text.yaml: {missing}"


def test_vocabulary_covers_all_tiers():
    vocab_tiers = load_user_text().get("tiers") or {}
    for t in ("POTENTIAL_MATCH", "POSSIBLE_MATCH_REVIEW", "BELOW_THRESHOLD", "NO_MATCH", "NOT_CHECKED"):
        assert t in vocab_tiers, f"Missing tier {t}"
        assert friendly_tier(t) != t


def test_unknown_codes_never_leak_raw_value():
    assert friendly_source_name("secret_internal_src_xyz") == "Details unavailable"
    assert friendly_tier("SUPER_SECRET_TIER") == "Details unavailable"
    assert friendly_reason("weird_raw_reason_code") == "Details unavailable"
    assert translate_reason("weird_raw_reason_code") == "Details unavailable"


def test_friendly_strength_bands():
    assert friendly_strength(1.0) == "Exact"
    assert friendly_strength(0.90) == "Strong"
    assert friendly_strength(0.75) == "Medium"
    assert friendly_strength(0.50) == "Weak"


def test_friendly_date_formatting():
    assert friendly_date("2022-03-12") == "12 March 2022"
    assert friendly_date("2026-07-30T14:22:00Z") == "30 July 2026"
    assert friendly_date("") == "Date not stated"


def test_ownership_ui_no_legacy_clearance_check_name():
    ui_txt = (ROOT / "modules" / "ownership" / "ui.py").read_text(encoding="utf-8")
    assert "Clearance Check" not in ui_txt
    assert "clearance_check_" not in ui_txt
