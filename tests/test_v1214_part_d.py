"""Tests for Part D Counterparty Risk Rating (D1-D6)."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

import openpyxl

from modules.reporting.generator import generate_reports
from modules.screening.risk_rating import (
    INDICATIVE_NOTICE,
    compute_counterparty_risk_rating,
    get_risk_config_audit_log,
    get_screening_policy_for_band,
    load_risk_config,
    score_to_band,
    update_risk_config,
)


def _mock_classifier(country: str, _cfg: dict) -> dict:
    c = (country or "").strip().lower()
    if c in ("iran", "north korea", "dprk", "syria", "cuba"):
        return {"comprehensive": True, "fatf_black": c in ("iran", "north korea", "dprk"), "fatf_grey": False, "eu_high_risk": False}
    if c in ("myanmar",):
        return {"comprehensive": False, "fatf_black": True, "fatf_grey": False, "eu_high_risk": False}
    if c in ("uae", "turkey"):
        return {"comprehensive": False, "fatf_black": False, "fatf_grey": True, "eu_high_risk": False}
    return {"comprehensive": False, "fatf_black": False, "fatf_grey": False, "eu_high_risk": False}


class TestCounterpartyRiskRating(unittest.TestCase):
    def test_d1_d2_points_boundaries_and_higher_layer_wins(self):
        cfg = load_risk_config()
        self.assertEqual(score_to_band(0, cfg), "Low")
        self.assertEqual(score_to_band(20, cfg), "Low")
        self.assertEqual(score_to_band(21, cfg), "Medium")
        self.assertEqual(score_to_band(50, cfg), "Medium")
        self.assertEqual(score_to_band(51, cfg), "High")

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "risk.db"
            # Inherent = 15 (FATF grey) + 5 (Energy) = 20 (Low); Findings = 20 (POSSIBLE) + 5 (missing DOB) = 25 (Medium)
            # Overall = higher of the two layers = Medium
            rr = compute_counterparty_risk_rating(
                "Sample Co",
                screening_findings={"unresolved_possible_hit": True, "missing_dob_or_id_key_persons": True},
                inherent_inputs={"exposure_countries": ["UAE"], "sector": "Energy"},
                country_classifier=_mock_classifier,
                history_db_path=db,
            )
            self.assertEqual(rr["inherent_score"], 20)
            self.assertEqual(rr["inherent_band"], "Low")
            self.assertEqual(rr["findings_score"], 25)
            self.assertEqual(rr["findings_band"], "Medium")
            self.assertEqual(rr["overall_band"], "Medium")
            self.assertEqual(rr["notice"], INDICATIVE_NOTICE)

            # High findings (>50) -> High
            rr_high = compute_counterparty_risk_rating(
                "High Co",
                screening_findings={"unresolved_likely_hit": True, "aircraft_bis_list": True},
                country_classifier=_mock_classifier,
                history_db_path=db,
            )
            self.assertEqual(rr_high["findings_score"], 70)
            self.assertEqual(rr_high["overall_band"], "High")

    def test_d2_each_override_sets_restricted(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "risk.db"
            r1 = compute_counterparty_risk_rating("OV1", screening_findings={"confirmed_match": True}, country_classifier=_mock_classifier, history_db_path=db)
            self.assertEqual(r1["overall_band"], "Restricted")

            r2 = compute_counterparty_risk_rating("OV2", ownership_findings={"ownership_threshold_met": True}, country_classifier=_mock_classifier, history_db_path=db)
            self.assertEqual(r2["overall_band"], "Restricted")

            r3 = compute_counterparty_risk_rating("OV3", inherent_inputs={"incorporation_country": "Iran"}, country_classifier=_mock_classifier, history_db_path=db)
            self.assertEqual(r3["overall_band"], "Restricted")

    def test_d4_lower_band_never_reduces_screening_lists_or_thresholds(self):
        for band in ("Low", "Medium", "High", "Restricted"):
            pol = get_screening_policy_for_band(band)
            self.assertFalse(pol["reduces_default_lists"])
            self.assertFalse(pol["reduces_default_thresholds"])

        # Screening engine grade for a LIKELY hit is independent of risk rating band
        from modules.screening.tiering import tier_single_entity, TIER_POTENTIAL_MATCH
        hit = tier_single_entity("Sberbank", {"name": "Sberbank", "match": 1.0, "sourceList": "us_ofac", "sourceID": "18715", "entityType": "organisation"}, query_type="Organisation")
        self.assertEqual(hit["tier"], TIER_POTENTIAL_MATCH)

    def test_d5_weight_change_logged_and_config_version_in_report(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            cfg_copy = td_p / "risk_score.yaml"
            shutil.copyfile(Path("config/risk_score.yaml"), cfg_copy)
            db = td_p / "risk.db"

            new_cfg = update_risk_config(
                {"version": "1.1", "inherent_factors": {"high_risk_sector": 25}},
                user="compliance_admin",
                reason="Board review weight update",
                path=cfg_copy,
                audit_db_path=db,
            )
            audit = get_risk_config_audit_log(audit_db_path=db)
            self.assertEqual(len(audit), 1)
            self.assertEqual(audit[0]["changed_by"], "compliance_admin")
            self.assertEqual(audit[0]["old_value"]["inherent_factors"]["high_risk_sector"], 5)
            self.assertEqual(audit[0]["new_value"]["inherent_factors"]["high_risk_sector"], 25)

            rr = compute_counterparty_risk_rating(
                "Sector Test Co",
                inherent_inputs={"sector": "Energy"},
                country_classifier=_mock_classifier,
                cfg=new_cfg,
                history_db_path=db,
            )
            self.assertEqual(rr["inherent_score"], 25)
            self.assertEqual(rr["overall_band"], "Medium")
            self.assertEqual(rr["config_version"], "1.1")

            # Re-screening with higher score triggers band_changed alert
            rr2 = compute_counterparty_risk_rating(
                "Sector Test Co",
                screening_findings={"unresolved_likely_hit": True, "aircraft_bis_list": True},
                inherent_inputs={"sector": "Energy"},
                country_classifier=_mock_classifier,
                cfg=new_cfg,
                history_db_path=db,
            )
            self.assertTrue(rr2["band_changed"])
            self.assertEqual(rr2["previous_band"], "Medium")
            self.assertEqual(rr2["overall_band"], "High")

            # Report includes Risk_Rating sheet with config version
            pdf_p, xlsx_p = generate_reports(
                search_type="Organisation",
                inputs={"name": "Sector Test Co"},
                overall_banner="CHECK",
                source_statuses=[],
                sanctions_hits=[],
                risk_rating=rr,
                skip_self_check=True,
            )
            self.assertTrue(pdf_p.is_file())
            wb = openpyxl.load_workbook(xlsx_p)
            self.assertIn("Risk_Rating", wb.sheetnames)
            vals = [c.value for row in wb["Risk_Rating"].iter_rows() for c in row]
            self.assertIn("1.1", vals)
            wb.close()


if __name__ == "__main__":
    unittest.main()
