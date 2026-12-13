"""
Real Mutation Testing Harness.
Each mutation temporarily modifies a real line/expression in the target module,
runs the named pytest test, restores the original file bytes in a finally block,
and records whether the test suite caught (killed) the mutant.
"""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

MUTATIONS: List[Dict[str, str]] = [
    {
        "id": "M1_ofac_50pct_operator",
        "file": "modules/ownership/engine.py",
        "target": "ofac_criteria_met = (ofac_aggregate >= 50.0)",
        "mutated": "ofac_criteria_met = (ofac_aggregate > 50.0)",
        "test": "tests/test_ownership_ubo.py::TestOwnershipUBO::test_01_ofac_faq_399_direct_50_pct",
    },
    {
        "id": "M2_uk_strict_gt_50",
        "file": "modules/ownership/engine.py",
        "target": "if d.share_pct > 50.0:",
        "mutated": "if d.share_pct >= 50.0:",
        "test": "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we10_eu_control_indicator_and_uk_multilevel_lookthrough",
    },
    {
        "id": "M3_eu_control_indicator",
        "file": "modules/ownership/engine.py",
        "target": "eu_criteria_met = eu_ownership_met",
        "mutated": "eu_criteria_met = eu_ownership_met or eu_control_indicator",
        "test": "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we10_eu_control_indicator_and_uk_multilevel_lookthrough",
    },
    {
        "id": "M4_imo_check_digit",
        "file": "modules/screening/identifiers.py",
        "target": "if digits[6] != expected_check:",
        "mutated": "if False:",
        "test": "tests/test_identifiers_and_translit.py::TestIdentifiersAndTranslit::test_01_imo_check_digit_validation",
    },
    {
        "id": "M5_corroboration_upgrade",
        "file": "modules/screening/identifiers.py",
        "target": "if res[\"dob_status\"] == \"MATCH\" and res[\"nat_status\"] == \"MATCH\":",
        "mutated": "if False:",
        "test": "tests/test_identifiers_and_translit.py::TestIdentifiersAndTranslit::test_03_corroboration_upgrade_orange_to_red",
    },
    {
        "id": "M6_scoring_name_only_penalty",
        "file": "modules/engine/scoring.py",
        "target": "NAME_ONLY_PENALTY_MULTIPLIER = 0.81225",
        "mutated": "NAME_ONLY_PENALTY_MULTIPLIER = 1.0",
        "test": "tests/test_tiering.py",
    },
    {
        "id": "M7_imo_validation_skipped",
        "file": "modules/screening/identifiers.py",
        "target": "if digits[6] != expected_check:",
        "mutated": "if False:",
        "test": "tests/test_part_d_matching_and_imo.py::test_d2_mutation_skipping_validation_fails",
    },
    {
        "id": "M8_fatf_no_30day_expiry",
        "file": "modules/common/source_manager.py",
        "target": "if now >= p_date:",
        "mutated": "if False:",
        "test": "tests/test_t15_remediation.py::TestT15Remediation::test_07_fatf_no_30_day_expiry",
    },
    {
        "id": "M9_candidate_union_disabled",
        "file": "modules/engine/engine.py",
        "target": "cands |= set(h)",
        "mutated": "cands = set(h) if not cands else (cands & set(h))",
        "test": "tests/test_t15_remediation.py::TestT15Remediation::test_06_candidate_selection_does_not_drop_partial_distinctive_tokens",
    },
    {
        "id": "M10_ofac_alt_refresh_disabled",
        "file": "modules/common/source_manager.py",
        "target": 'if source_id == "us_ofac":',
        "mutated": "if False:",
        "test": "tests/test_t15_remediation.py::TestT15Remediation::test_12_ofac_refresh_downloads_alt_csv_companion",
    },
    {
        "id": "M11_index_rebuild_skipped",
        "file": "modules/common/source_manager.py",
        "target": "rebuild_source_raw_index(source_id)",
        "mutated": "pass",
        "test": "tests/test_t15_remediation.py::TestT15Remediation::test_15_refresh_rebuilds_raw_index_on_change",
    },
    {
        "id": "M12_failed_source_clear",
        "file": "modules/screening/tiering.py",
        "target": '"tier": TIER_NOT_CHECKED,',
        "mutated": '"tier": TIER_NO_MATCH,',
        "test": "tests/test_ui.py::TestSanctionCheckUI::test_simulated_screening_engine_down_incomplete_banner",
    },
    {
        "id": "M13_phonetic_disabled",
        "file": "modules/screening/tiering.py",
        "target": "if PHONETIC_ENABLED and tier in [TIER_BELOW_THRESHOLD, TIER_NO_MATCH]",
        "mutated": "if False and tier in [TIER_BELOW_THRESHOLD, TIER_NO_MATCH]",
        "test": "tests/test_phonetic.py::test_phonetic_integration_kadhafi_elevation",
    },
    {
        "id": "M14_ui_identifier_propagation_disabled",
        "file": "app/app.py",
        "target": "identifiers=active_identifiers or None,",
        "mutated": "identifiers=None,",
        "test": "tests/test_ui.py::TestSanctionCheckUI::test_ui_identifier_propagation_to_screening",
    },
    {
        "id": "M15_stale_cache_accepted",
        "file": "modules/engine/engine.py",
        "target": 'cache_key = hashlib.sha256((";".join(file_signatures) + ":json_v4").encode()).hexdigest()[:24]',
        "mutated": 'cache_key = "static_stale_cache_key"',
        "test": "tests/test_t15_remediation.py::TestT15Remediation::test_13_engine_cache_invalidates_on_source_hash_change",
    },
    {
        "id": "M16_hardcoded_pub_date",
        "file": "modules/common/source_manager.py",
        "target": "if file_path and file_path.is_file():",
        "mutated": 'return "2026-10-18", "Hardcoded"',
        "test": "tests/test_list_dates.py::test_extract_known_publication_dates",
    },
    {
        "id": "M17_golden_health_gate_skip",
        "file": "tests/test_golden.py",
        "target": 'raise AssertionError(f"Python screening engine is not healthy: {health}")',
        "mutated": 'raise unittest.SkipTest("skipped")',
        "test": "tests/test_t15_remediation.py::TestT15Remediation::test_14_golden_health_gate_forbids_skip",
    },
    {
        "id": "M18_skip_records_rebuild",
        "file": "modules/common/source_manager.py",
        "target": "rebuild_source_records_cache(source_id, content_hash=compute_sha256(current_file))",
        "mutated": "pass",
        "test": "tests/test_t15_remediation.py::TestT15Remediation::test_17_refresh_updates_full_record_and_pdf",
    },
]


def run_mutation(m: Dict[str, str]) -> Dict[str, Any]:
    fpath = PROJECT_ROOT / m["file"]
    original_bytes = fpath.read_bytes()
    original_text = original_bytes.decode("utf-8")

    if m["target"] not in original_text:
        return {
            "id": m["id"],
            "file": m["file"],
            "test": m["test"],
            "killed": False,
            "error": "Target pattern not found in source file",
        }

    mutated_text = original_text.replace(m["target"], m["mutated"], 1)
    try:
        fpath.write_bytes(mutated_text.encode("utf-8"))
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", m["test"], "-q", "--tb=short"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
        )
        killed = proc.returncode != 0
        failed_line = ""
        for line in (proc.stdout + "\n" + proc.stderr).splitlines():
            if line.startswith("FAILED ") or "AssertionError" in line:
                failed_line = line.strip()
                break
        return {
            "id": m["id"],
            "file": m["file"],
            "test": m["test"],
            "killed": killed,
            "returncode": proc.returncode,
            "test_failed": failed_line if killed else None,
        }
    finally:
        fpath.write_bytes(original_bytes)


def main() -> int:
    results = [run_mutation(m) for m in MUTATIONS]
    out_path = PROJECT_ROOT / "reviews" / "mutation_results.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")

    killed_count = sum(1 for r in results if r["killed"])
    print(f"Mutation testing complete: {killed_count}/{len(results)} mutants killed.")
    for r in results:
        status = "KILLED" if r["killed"] else "SURVIVED"
        print(f"  [{status}] {r['id']} -> {r['test']} ({r.get('test_failed') or r.get('error') or 'no failure'})")
    return 0 if killed_count == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
