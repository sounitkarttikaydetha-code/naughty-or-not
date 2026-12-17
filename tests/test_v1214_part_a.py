"""Tests for v1.2.14 Part A demo fixes (A1-A6)."""

from __future__ import annotations

import unittest

from modules.common.records_store import build_structured_record_sections, get_record
from modules.engine.engine import PythonEngine
from modules.india.client import IndiaClient
from modules.screening.identifiers import validate_and_normalize_imo
from modules.screening.tiering import (
    TIER_BELOW_THRESHOLD,
    TIER_NO_MATCH,
    TIER_POSSIBLE_MATCH,
    TIER_POTENTIAL_MATCH,
    screen_query_all_lists,
    tier_india_results,
)


class TestV1214PartA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pathlib import Path
        raw_dir = Path("data/raw")
        cls.eng = PythonEngine(data_dir=raw_dir) if (raw_dir / "eu_csl.xml").is_file() else PythonEngine()
        cls.ic = IndiaClient()

    def test_a1_mha_hits_and_full_records_show_details_not_only_id(self):
        for q in ("Lashkar-e-Tayyiba", "Hafiz Saeed", "Islamic Research Foundation"):
            res = self.ic.screen(q)
            tr = tier_india_results(q, res)
            self.assertTrue(tr["hits"], f"Expected MHA hit for {q}")
            hit = tr["hits"][0]
            self.assertTrue(hit.get("primary_name"))
            self.assertTrue(hit.get("record_id"))
            self.assertTrue(hit.get("schedule"))
            rec = get_record(hit["source_list"], hit["record_id"])
            self.assertIsNotNone(rec)
            secs = build_structured_record_sections(rec, source_id=hit["source_list"])
            self.assertIn("Identity", secs)
            id_labels = {lbl for lbl, _ in secs["Identity"]}
            self.assertIn("Schedule / List", id_labels)
            self.assertIn("Entry number", id_labels)
            self.assertIn("Official record", secs)

    def test_a2_non_latin_queries_match_without_generic_single_word_cap(self):
        for q in (
            "Николай Анатольевич ЕВМЕНОВ",
            "جودت ابراهيم صافي",
            "عبد المجيد عزيز الزنداني",
        ):
            res = screen_query_all_lists(q, client=self.eng)
            tiers = [v["best_hit"]["tier"] for v in res.values() if v.get("best_hit")]
            reasons = [v["best_hit"]["reason"] for v in res.values() if v.get("best_hit")]
            self.assertTrue(
                any(t in (TIER_POTENTIAL_MATCH, TIER_POSSIBLE_MATCH) for t in tiers),
                f"Expected POSSIBLE or LIKELY for {q}, got {tiers} ({reasons})",
            )
            self.assertNotIn("generic_single_word", reasons)

    def test_a3_exact_strong_alias_match_is_likely(self):
        for q in ("Vitalij Fridrichovič Kiľčevskij", "Anatoly Evgenyevich KARPOV"):
            res = screen_query_all_lists(q, client=self.eng)
            eu_tier = res["eu_csl"]["best_hit"]["tier"]
            self.assertEqual(eu_tier, TIER_POTENTIAL_MATCH, f"Expected LIKELY on eu_csl for {q}, got {res['eu_csl']['best_hit']}")

    def test_a4_generic_and_sector_words_never_above_info_for_organisations(self):
        for q in (
            "Deccan Precision Components Private Limited",
            "Acme Development Limited",
            "Vindhya Auto Motors Limited",
        ):
            res = screen_query_all_lists(q, client=self.eng, query_type="Organisation")
            for src, lr in res.items():
                for h in lr.get("red_hits", []) + lr.get("orange_hits", []):
                    self.fail(f"Unexpected {h['tier']} on {src} for clean sector name '{q}': {h}")

    def test_a5_ofac_passport_indexed_and_listed_invalid_imo_allowed(self):
        # OFAC passport in remarks (e.g. 1084010 or Q081061)
        res = screen_query_all_lists("1084010", client=self.eng, identifiers=["1084010"])
        self.assertEqual(res["us_ofac"]["best_hit"]["tier"], TIER_POTENTIAL_MATCH)

        # Invalid check digit NOT on any list -> rejected
        ok_bad, _, _ = validate_and_normalize_imo("9056464")
        self.assertFalse(ok_bad)

        # Invalid check digit that DOES appear on a loaded list -> allowed with warning
        # Pick any 7-digit numeric key from loaded id_index_by_source that fails SOLAS check digit
        from modules.screening.identifiers import validate_imo
        bad_listed = None
        for id_map in self.eng.id_index_by_source.values():
            for k in id_map:
                if k.isdigit() and len(k) == 7 and not validate_imo(k)[0]:
                    bad_listed = k
                    break
            if bad_listed:
                break
        if bad_listed:
            ok_l, norm_l, warn_l = validate_and_normalize_imo(bad_listed)
            self.assertTrue(ok_l)
            self.assertEqual(norm_l, bad_listed)
            self.assertIn("appears on a sanctions list", warn_l)


if __name__ == "__main__":
    unittest.main()
