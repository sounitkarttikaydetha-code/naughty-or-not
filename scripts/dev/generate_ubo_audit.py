"""
Audit Generator for Beneficial Ownership & Control Requirements Matrix.
Runs pytest on each mapped requirement's real test node and records the actual outcome.
A requirement with no mapped test or a failing test is recorded as 'No'.
Outputs reviews/UBO_REQUIREMENTS_MATRIX.md.
"""

from pathlib import Path
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# (req_id, description, category, pytest_node_or_None)
REQUIREMENTS: List[Tuple[int, str, str, Optional[str]]] = [
    (1, "Counterparty fields (Legal Name, Jurisdiction, Reg No, LEI/Tax ID, Address)", "E1", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we5_seven_sheet_template_and_roundtrip"),
    (2, "Ownership rows: share %, voting %, holding type, source doc & date, verification level", "E1", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we5_seven_sheet_template_and_roundtrip"),
    (3, "Control rows (board seats, voting rights, veto, appointment powers)", "E1", "tests/test_ownership_ubo.py::TestOwnershipUBO::test_05_uk_board_control_and_appointment_power"),
    (4, "Key persons (directors, senior managing officials, trustees)", "E1", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we9_smo_fallback_and_natural_person_resolution"),
    (5, "Validation: Holdings into one entity must not exceed 100%", "E1", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we7_holdings_exceed_100_and_cycle_detection"),
    (6, "'Undisclosed ownership: X%' displayed for any shortfall", "E1", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we4_alpha_ground_services_complex_case"),
    (7, "20% diligence trigger (diligence_trigger_pct = 20) + KYC incomplete flag", "E1", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we1_effective_20_pct_diligence_trigger"),
    (8, "10% marker (india_bo_marker_pct = 10) 'Above the Indian beneficial-owner threshold' info-only", "E1", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we2_direct_19_9_pct_marker_only"),
    (9, "Cycle detection in ownership hierarchy", "E1", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we7_holdings_exceed_100_and_cycle_detection"),
    (10, "7-sheet Excel template with dropdowns", "Import", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we5_seven_sheet_template_and_roundtrip"),
    (11, "Import preview showing errors and warnings", "Import", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we5_seven_sheet_template_and_roundtrip"),
    (12, "Export including Results and Regime_Verdicts sheets; round-trip", "Import", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we5_seven_sheet_template_and_roundtrip"),
    (13, "Mapping files: built-in & user folder; yaml.safe_load only", "Import", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we12_mappings_and_sha256_hash"),
    (14, "Word (.docx) import with python-docx", "Import", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we6_word_docx_import"),
    (15, "Shipped mapping kyc_annexure1_draft_2026-10.yaml", "Import", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we12_mappings_and_sha256_hash"),
    (16, "Mapping name, version, and SHA-256 hash recorded", "Import", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we12_mappings_and_sha256_hash"),
    (17, "Every party in corporate tree is screened against local lists", "E2", "tests/test_ownership_ubo.py::TestOwnershipUBO::test_09_auto_screening_with_real_local_records"),
    (18, "Dispositions: Unresolved / Confirmed match / False positive", "E2", None),
    (19, "'If possible matches are confirmed' scenario analysis", "E2", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we4_alpha_ground_services_complex_case"),
    (20, "OFAC: 50% or more; aggregation across persons and programmes", "E3", "tests/test_ownership_ubo.py::TestOwnershipUBO::test_04_ofac_faq_401_example_3_aggregation_of_blocked_persons"),
    (21, "EU: 50% or more; control indicator: assess for board/control relation", "E3", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we10_eu_control_indicator_and_uk_multilevel_lookthrough"),
    (22, "UK: >50% shares/votes across multiple levels or board majority", "E3", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we10_eu_control_indicator_and_uk_multilevel_lookthrough"),
    (23, "UN and MHA: any listed owner or key person is flagged", "E3", "tests/test_ownership_ubo.py::TestOwnershipUBO::test_05_uk_board_control_and_appointment_power"),
    (24, "BIS affiliates flag: 50%+ owner on Entity List gets 'verify current rule'", "E3", None),
    (25, "Every rule value loaded from config/ubo_rules.yaml", "E3", None),
    (26, "Calculation trace detailing every step of aggregation", "E3", "tests/test_ownership_ubo.py::TestOwnershipUBO::test_02_ofac_faq_401_example_1_multi_tier_blocked_pass_through"),
    (27, "'Result depends on undisclosed X%' flag", "E3", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we4_alpha_ground_services_complex_case"),
    (28, "Verdict wording: statutory terminology (never plain 'CLEAR')", "E3", "tests/test_ownership_ubo.py::TestOwnershipUBO::test_06_automatic_audit_logging_without_four_eyes"),
    (29, "Effective (look-through) ownership calculated separately", "E3a", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we1_effective_20_pct_diligence_trigger"),
    (30, "Resolution to natural persons with 'Ultimate owner not identified'", "E3a", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we9_smo_fallback_and_natural_person_resolution"),
    (31, "Senior managing official as fallback", "E3a", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we9_smo_fallback_and_natural_person_resolution"),
    (32, "Trusts handling: settlor, trustees, protector, beneficiaries", "E3a", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we8_trust_and_nominee_evaluation"),
    (33, "Nominee look-through", "E3a", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we8_trust_and_nominee_evaluation"),
    (34, "Verification level on every line", "E3a", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we5_seven_sheet_template_and_roundtrip"),
    (35, "Structure risk indicators", "E3a", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we4_alpha_ground_services_complex_case"),
    (36, "Automatic append-only audit line (Prepared by Windows user at time; four-eyes removed)", "E3a", "tests/test_ownership_ubo.py::TestOwnershipUBO::test_06_automatic_audit_logging_without_four_eyes"),
    (37, "Evidence pack generation (combined PDF and Excel)", "E3a", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we11_evidence_pack_generation"),
    (38, "Regime verdict panels (OFAC, EU, UK, UN/MHA)", "E5", "tests/test_ubo_advanced.py::TestUBOAdvanced::test_we10_eu_control_indicator_and_uk_multilevel_lookthrough"),
    (39, "Append-only tables ownership_checks and ownership_parties in SQLite", "E5", "tests/test_ownership_ubo.py::TestOwnershipUBO::test_06_automatic_audit_logging_without_four_eyes"),
]


def _run_pytest_node(node: str) -> bool:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", node, "-q", "--tb=no"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0


def main() -> int:
    unique_nodes = sorted({n for _, _, _, n in REQUIREMENTS if n})
    results_cache: Dict[str, bool] = {}
    for node in unique_nodes:
        results_cache[node] = _run_pytest_node(node)

    lines = [
        "# Beneficial Ownership & Control Requirements Matrix (Computed)",
        "",
        "| # | Category | Requirement | Mapped Test | Verified |",
        "|---|---|---|---|---|",
    ]
    yes_count = 0
    for req_id, desc, cat, node in REQUIREMENTS:
        if node is None:
            status = "No"
            node_disp = "— (no mapped test)"
        else:
            passed = results_cache.get(node, False)
            status = "Yes" if passed else "No"
            node_disp = f"`{node}`"
        if status == "Yes":
            yes_count += 1
        lines.append(f"| {req_id} | {cat} | {desc} | {node_disp} | {status} |")

    lines.append("")
    lines.append(f"**Summary:** {yes_count} / {len(REQUIREMENTS)} requirements verified by passing pytest nodes.")
    out_path = PROJECT_ROOT / "reviews" / "UBO_REQUIREMENTS_MATRIX.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"UBO audit complete: {yes_count}/{len(REQUIREMENTS)} verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
