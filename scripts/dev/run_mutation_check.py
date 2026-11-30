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
        "id": "M7_opensanctions_default_off",
        "file": "modules/common/install_options.py",
        "target": 'return bool(load_install_options().get("opensanctions_enabled", False))',
        "mutated": "return True",
        "test": "tests/test_opensanctions_optional.py",
    },
    {
        "id": "M8_fatf_no_30day_expiry",
        "file": "modules/common/source_manager.py",
        "target": "if now >= p_date:",
        "mutated": "if False:",
        "test": "tests/test_t15_remediation.py::TestT15Remediation::test_07_fatf_no_30_day_expiry",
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
