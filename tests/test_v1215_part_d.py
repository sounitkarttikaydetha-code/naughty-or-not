"""Part D tests: independent profile quality check, MHA suggestions, and stability."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modules.screening.profiles import build_consolidated_profiles


def test_check_profile_quality_does_not_import_merge_code() -> None:
    src_path = ROOT / "scripts" / "dev" / "check_profile_quality.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "modules.screening.profiles" not in alias.name
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert "modules.screening.profiles" not in mod


def test_mha_never_merges_and_shows_possibly_same_as(tmp_path: Path) -> None:
    db_path = tmp_path / "hist.db"
    results = {
        "mha_fourth_schedule": {
            "red_hits": [
                {
                    "source_list": "mha_fourth_schedule",
                    "source_id": "MHA-4-001",
                    "primary_name": "Hafiz Muhammad Saeed",
                    "matched_name": "Hafiz Muhammad Saeed",
                    "entity_type": "person",
                    "tier": "POTENTIAL_MATCH",
                    "score": 1.0,
                    "entity": {"sourceList": "mha_fourth_schedule", "sourceID": "MHA-4-001", "name": "Hafiz Muhammad Saeed"},
                }
            ],
            "orange_hits": [],
        },
        "un_csl": {
            "red_hits": [
                {
                    "source_list": "un_csl",
                    "source_id": "QDi.263",
                    "primary_name": "Hafiz Muhammad Saeed",
                    "matched_name": "Hafiz Muhammad Saeed",
                    "entity_type": "person",
                    "tier": "POTENTIAL_MATCH",
                    "score": 1.0,
                    "entity": {
                        "sourceList": "un_csl",
                        "sourceID": "QDi.263",
                        "name": "Hafiz Muhammad Saeed",
                        "raw_fields": {"UN Reference Number": "QDi.263"},
                    },
                }
            ],
            "orange_hits": [],
        },
    }
    profiles = build_consolidated_profiles(results, history_db_path=db_path)
    assert len(profiles) == 2
    mha_prof = next(p for p in profiles if any(s.startswith("mha") for s, _ in p["record_keys"]))
    un_prof = next(p for p in profiles if any(s == "un_csl" for s, _ in p["record_keys"]))
    assert mha_prof["profile_id"] != un_prof["profile_id"]
    assert len(mha_prof["possibly_same_as"]) == 1
    assert un_prof["profile_id"] in mha_prof["possibly_same_as"][0]["label"]
    assert "possibly the same as" in mha_prof["possibly_same_as"][0]["label"]


def test_same_name_different_dob_never_merges(tmp_path: Path) -> None:
    db_path = tmp_path / "hist.db"
    results = {
        "us_ofac_sdn": {
            "red_hits": [
                {
                    "source_list": "us_ofac_sdn",
                    "source_id": "1001",
                    "primary_name": "Wei Zhang",
                    "matched_name": "Wei Zhang",
                    "entity_type": "person",
                    "tier": "POTENTIAL_MATCH",
                    "score": 1.0,
                    "entity": {"sourceList": "us_ofac_sdn", "sourceID": "1001", "name": "Wei Zhang", "raw_fields": {"dob": "1970-01-01"}},
                }
            ],
            "orange_hits": [],
        },
        "uk_csl": {
            "red_hits": [
                {
                    "source_list": "uk_csl",
                    "source_id": "2002",
                    "primary_name": "Wei Zhang",
                    "matched_name": "Wei Zhang",
                    "entity_type": "person",
                    "tier": "POTENTIAL_MATCH",
                    "score": 1.0,
                    "entity": {"sourceList": "uk_csl", "sourceID": "2002", "name": "Wei Zhang", "raw_fields": {"dob": "1985-05-12"}},
                }
            ],
            "orange_hits": [],
        },
    }
    profiles = build_consolidated_profiles(results, history_db_path=db_path)
    assert len(profiles) == 2


def test_run_profile_quality_check_on_snapshot(tmp_path: Path) -> None:
    from scripts.dev.check_profile_quality import run_profile_quality_check

    snap = ROOT / "tests" / "fixtures" / "lists_snapshot"
    out_xlsx = tmp_path / "PROFILE_SAMPLE.xlsx"
    out_json = tmp_path / "report.json"
    report = run_profile_quality_check(
        data_dir=snap,
        out_xlsx=out_xlsx,
        out_json=out_json,
        max_xref_groups=50,
    )
    assert out_xlsx.exists()
    assert out_json.exists()
    assert report["same_name_different_dob_merged"] == 0
    assert report["mha"]["mha_merged_with_global"] == 0
    assert report["stability"]["stability_pct"] == 100.0
    wb = load_workbook(out_xlsx)
    assert "Merged_Profiles_200" in wb.sheetnames
    assert "Near_Miss_Pairs_100" in wb.sheetnames
