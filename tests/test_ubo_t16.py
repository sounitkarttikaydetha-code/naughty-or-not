"""
Targeted UBO assertions for T16 Section E:
1. Match disposition (unresolved/confirmed/false positive), immutable original screening result, append-only change record.
2. BIS Entity List affiliate indicator at the 50.0% boundary, explicitly labelled for regulatory review rather than automatic legal conclusion.
3. Every active UBO rule setting appearing accurately in PDF and Excel evidence packs.
"""

import tempfile
import unittest
from pathlib import Path

import openpyxl
from pypdf import PdfReader

from modules.ownership.engine import UBOEngine
from modules.ownership.models import Counterparty, DispositionType, Holding


class TestUBOT16Assertions(unittest.TestCase):
    """Independent tests for Section E UBO assertions."""

    def test_01_disposition_immutable_screening_hit_and_append_only_history(self):
        original_hit = {
            "source": "us_ofac",
            "source_id": "17013",
            "tier": "POSSIBLE_MATCH_REVIEW",
            "score": 0.72,
            "matched_name": "SAMPLE ENTITY",
        }
        h = Holding(
            shareholder_name="Sample Corp",
            entity_name="Target Co",
            share_pct=60.0,
            user_override=DispositionType.UNRESOLVED,
            screening_hit=original_hit,
        )
        self.assertFalse(h.is_blocked)
        self.assertEqual(h.disposition_history, [])

        # Confirm match -> becomes blocked, history has 1 entry, original_hit untouched
        h.set_disposition(DispositionType.CONFIRMED_MATCH, actor="analyst_a", reason="Verified registry ID")
        self.assertTrue(h.is_blocked)
        self.assertEqual(len(h.disposition_history), 1)
        self.assertEqual(h.disposition_history[0]["from_disposition"], DispositionType.UNRESOLVED)
        self.assertEqual(h.disposition_history[0]["to_disposition"], DispositionType.CONFIRMED_MATCH)
        self.assertEqual(h.screening_hit, original_hit)

        # Change to False positive -> unblocked, history is append-only (2 entries), original_hit still immutable
        h.set_disposition(DispositionType.FALSE_POSITIVE, actor="analyst_b", reason="Different jurisdiction")
        self.assertFalse(h.is_blocked)
        self.assertEqual(len(h.disposition_history), 2)
        self.assertEqual(h.disposition_history[0]["to_disposition"], DispositionType.CONFIRMED_MATCH)
        self.assertEqual(h.disposition_history[1]["from_disposition"], DispositionType.CONFIRMED_MATCH)
        self.assertEqual(h.disposition_history[1]["to_disposition"], DispositionType.FALSE_POSITIVE)
        self.assertEqual(h.screening_hit, original_hit)

    def test_02_bis_affiliate_indicator_boundary_and_regulatory_review_label(self):
        eng = UBOEngine()
        cp = Counterparty(name="Target Subsidiary")

        # Below boundary (49.9%) -> no BIS affiliate indicator
        res_below = eng.evaluate_structure(
            cp,
            [Holding(shareholder_name="BIS Listed Parent", entity_name="Target Subsidiary", share_pct=49.9, is_blocked=True, blocked_source="us_csl")],
            auto_screen=False,
        )
        self.assertEqual(res_below.bis_affiliate_flags, [])

        # At boundary (50.0%) -> BIS affiliate indicator present, labelled for regulatory review ('verify current rule'),
        # and does NOT trigger OFAC/EU/UK automatic statutory criteria_met conclusions
        res_at = eng.evaluate_structure(
            cp,
            [Holding(shareholder_name="BIS Listed Parent", entity_name="Target Subsidiary", share_pct=50.0, is_blocked=True, blocked_source="us_csl")],
            auto_screen=False,
        )
        self.assertEqual(len(res_at.bis_affiliate_flags), 1)
        flag = res_at.bis_affiliate_flags[0]
        self.assertEqual(flag["holding_pct"], 50.0)
        self.assertEqual(flag["label"], "verify current rule")
        self.assertIn("verify current rule", flag["note"])
        self.assertFalse(res_at.ofac_verdict.get("criteria_met"))
        self.assertFalse(res_at.eu_verdict.get("criteria_met"))
        self.assertFalse(res_at.uk_verdict.get("criteria_met"))

    def test_03_active_ubo_rule_settings_in_pdf_and_excel_evidence_packs(self):
        eng = UBOEngine()
        rules = eng.config
        cp = Counterparty(name="Rule Audit Target")
        res = eng.evaluate_structure(
            cp,
            [Holding(shareholder_name="Investor A", entity_name="Rule Audit Target", share_pct=25.0)],
            auto_screen=False,
        )
        with tempfile.TemporaryDirectory() as td:
            pdf_path, excel_path = eng.generate_ubo_evidence_pack(res, output_dir=Path(td))
            self.assertTrue(pdf_path.is_file())
            self.assertTrue(excel_path.is_file())

            # Check PDF text for every active rule setting
            reader = PdfReader(str(pdf_path))
            pdf_text = "\n".join(p.extract_text() or "" for p in reader.pages)
            self.assertIn(f"OFAC {rules['ofac']['operator']} {rules['ofac']['threshold_percent']}%", pdf_text)
            self.assertIn(f"EU {rules['eu']['operator']} {rules['eu']['threshold_percent']}%", pdf_text)
            self.assertIn(f"UK {rules['uk']['operator']} {rules['uk']['threshold_percent']}%", pdf_text)
            self.assertIn(str(rules["diligence_trigger_label"]), pdf_text)
            self.assertIn(f"{rules['diligence_trigger_pct']}%", pdf_text)
            self.assertIn(f"{rules['india_bo_marker_pct']}%", pdf_text)
            self.assertIn(str(rules["bis_affiliates"]["flag_label"]), pdf_text)

            # Check Excel Regime_Verdicts sheet for every active rule setting
            wb = openpyxl.load_workbook(str(excel_path), data_only=True)
            ws = wb["Regime_Verdicts"]
            excel_rows = "\n".join(" | ".join(str(c) for c in row if c is not None) for row in ws.iter_rows(values_only=True))
            self.assertIn("50.0%", excel_rows)
            self.assertIn(str(rules["diligence_trigger_label"]), excel_rows)
            self.assertIn(f"{rules['diligence_trigger_pct']}%", excel_rows)
            self.assertIn(f"{rules['india_bo_marker_pct']}%", excel_rows)
            self.assertIn(str(rules["bis_affiliates"]["flag_label"]), excel_rows)


if __name__ == "__main__":
    unittest.main()
