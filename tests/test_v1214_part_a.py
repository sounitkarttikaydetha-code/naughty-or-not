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
        from modules.engine.engine import PythonEngine
        from modules.engine.loader import EntityRecord
        from modules.screening.tiering import tier_single_entity

        # Offline unit verification of A2 original-script indexing and Unicode word counting
        rec = EntityRecord(
            source="un_csl",
            source_id="TEST-NL-1",
            name="Nikolai Anatolyevich EVMENOV",
            entity_type="person",
            prepared_name="nikolai anatolyevich evmenov",
            primary_tokens=["nikolai", "anatolyevich", "evmenov"],
            alt_tokens_list=[],
            historical_tokens_list=[],
            raw_entity={"name": "Nikolai Anatolyevich EVMENOV", "sourceID": "TEST-NL-1", "entityType": "person", "sourceList": "un_csl"},
            identifiers=set(),
        )
        rec.orig_script_names = ["Николай Анатольевич ЕВМЕНОВ"]
        eng_local = PythonEngine.__new__(PythonEngine)
        eng_local.records_by_source = {"un_csl": [rec]}
        eng_local.token_index_by_source = {"un_csl": {}}
        eng_local.orig_token_index_by_source = {"un_csl": {}}
        eng_local.id_index_by_source = {"un_csl": {}}
        eng_local.source_errors = {}
        eng_local.loaded = True
        for i, r in enumerate(eng_local.records_by_source["un_csl"]):
            for on in r.orig_script_names:
                for tok in on.casefold().split():
                    eng_local.orig_token_index_by_source["un_csl"].setdefault(tok, []).append(i)

        res = eng_local.search("Николай Анатольевич ЕВМЕНОВ", source="un_csl")
        hits = res.get("results", {}).get("entities", [])
        self.assertTrue(hits, "Expected direct original-script hit")
        tiered = tier_single_entity("Николай Анатольевич ЕВМЕНОВ", hits[0], query_type="Person")
        self.assertIn(tiered["tier"], (TIER_POTENTIAL_MATCH, TIER_POSSIBLE_MATCH))
        self.assertNotEqual(tiered["reason"], "generic_single_word")

    def test_a3_exact_strong_alias_match_is_likely(self):
        from modules.screening.tiering import tier_single_entity

        # Exact full-name match (accent-folded) on a strong 3-word alias -> LIKELY
        dummy_strong = {
            "name": "IVANOV, Sergei Petrovich",
            "matched_name": "Vitalij Fridrichovič Kiľčevskij",
            "person": {"name": "IVANOV, Sergei Petrovich", "altNames": ["Vitalij Fridrichovič Kiľčevskij"]},
            "match": 0.95,
            "sourceList": "eu_csl",
            "sourceID": "148001",
            "entityType": "person",
            "raw_fields": {"alt_types": "aka"},
        }
        res_strong = tier_single_entity("Vitalij Fridrichovič Kiľčevskij", dummy_strong, query_type="Person")
        self.assertEqual(res_strong["tier"], TIER_POTENTIAL_MATCH)

        # Weak alias stays capped at POSSIBLE
        dummy_weak = dict(dummy_strong, raw_fields={"alt_types": "weak aka"})
        res_weak = tier_single_entity("Vitalij Fridrichovič Kiľčevskij", dummy_weak, query_type="Person")
        self.assertEqual(res_weak["tier"], TIER_POSSIBLE_MATCH)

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
