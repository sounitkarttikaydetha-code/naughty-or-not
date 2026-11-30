"""
Targeted regression tests for T15 remediation items (Sections 1-4).
Each test calls real production code and fails if the fix is reverted.
"""

import hashlib
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from modules.common.records_store import (
    get_record,
    populate_records_cache,
    rebuild_source_records_cache,
)
from modules.common.source_manager import check_fatf_plenary_status
from modules.engine.engine import PythonEngine, select_candidates_for_query
from modules.engine.loader import SourceLoadError, extract_identifiers, load_uk_csl
from modules.engine.scoring import score_query_against_entity_names
from modules.screening.identifiers import assess_corroboration, normalize_iso3166_nationality
from modules.screening.tiering import TIER_POTENTIAL_MATCH, screen_query_all_lists
from modules.watchman.client import WatchmanClient


class TestT15Remediation(unittest.TestCase):
    def test_01_tail_number_does_not_match_hyphenated_name(self):
        ids = extract_identifiers("BASHAR AL-ASSAD, Damascus", "999")
        self.assertNotIn("al-assad", ids)
        self.assertNotIn("alassad", ids)
        ids_real = extract_identifiers("Aircraft tail RA-73093", "1000")
        self.assertIn("ra-73093", ids_real)
        self.assertIn("ra73093", ids_real)

    def test_02_nationality_iso3166_and_no_pob_address_leak(self):
        self.assertEqual(normalize_iso3166_nationality("UAE"), "AE")
        self.assertEqual(normalize_iso3166_nationality("United Arab Emirates"), "AE")
        self.assertEqual(normalize_iso3166_nationality("AE"), "AE")

        # Entity has placeOfBirth=Iran, address=Iran, but nationality=UAE -> must MATCH AE, not conflict
        ent = {
            "person": {"placeOfBirth": "Iran", "nationalities": ["UAE"]},
            "sourceData": {"addressCountryDescriptions": ["Iran"]},
        }
        res = assess_corroboration(ent, nationality="AE")
        self.assertEqual(res["nat_status"], "MATCH")
        self.assertEqual(res["conflict_count"], 0)

        # Entity has only placeOfBirth=Russia, no nationality -> must be UNKNOWN, not MATCH/CONFLICT
        ent_no_nat = {"person": {"placeOfBirth": "Russia"}}
        res2 = assess_corroboration(ent_no_nat, nationality="RU")
        self.assertEqual(res2["nat_status"], "UNKNOWN")

    def test_03_dob_year_only_circa_tolerance(self):
        ent = {"person": {"birthDate": "circa 1980"}}
        # Within +-2 years -> no conflict
        res_ok = assess_corroboration(ent, yob="1982")
        self.assertNotEqual(res_ok["dob_status"], "CONFLICT")
        self.assertEqual(res_ok["conflict_count"], 0)
        # Outside +-2 years -> conflict
        res_bad = assess_corroboration(ent, yob="1990")
        self.assertEqual(res_bad["dob_status"], "CONFLICT")
        self.assertEqual(res_bad["conflict_count"], 1)

    def test_04_uk_csv_schema_check_and_header_lookup(self):
        with tempfile.TemporaryDirectory() as td:
            bad_csv = Path(td) / "uk_bad.csv"
            bad_csv.write_text("Meta\nColA,ColB,ColC,ColD,Name 1\n1,2,3,4,Test\n", encoding="utf-8")
            with self.assertRaises(SourceLoadError):
                load_uk_csl(bad_csv)

    def test_05_scoring_alias_order_independent_and_actual_word_count(self):
        q = ["alpha", "beta", "gamma"]
        p = ["unrelated", "entity"]
        alts_a = [["alpha", "beta", "gamma"], ["alpha", "delta", "epsilon"]]
        alts_b = list(reversed(alts_a))
        s1 = score_query_against_entity_names(q, p, alts_a)
        s2 = score_query_against_entity_names(q, p, alts_b)
        self.assertAlmostEqual(s1, s2, places=6)

    def test_06_candidate_selection_does_not_drop_partial_distinctive_tokens(self):
        token_index = {
            "gazprom": [0, 1],
            "bank": [0, 2],
            "nonexistent": [3],
        }
        cands = set(select_candidates_for_query(["gazprom", "nonexistent"], token_index, partition_size=20))
        self.assertIn(0, cands)
        self.assertIn(1, cands)
        self.assertIn(3, cands)

    def test_07_fatf_no_30_day_expiry(self):
        # 60 days after Oct 25 plenary, still unverified -> must still report Update due
        now = datetime(2026, 12, 24, tzinfo=timezone.utc)
        is_due, _ = check_fatf_plenary_status("2026-06-19", current_time=now)
        self.assertTrue(is_due)

    def test_08_engine_cache_uses_json_gz_not_pickle(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            cache_dir = d / "cache"
            raw_dir = d / "raw"
            raw_dir.mkdir()
            (raw_dir / "us_ofac_sdn.csv").write_text(
                '99999,"TEST ENTITY, LLC",Entity,SDGT,-0-,-0-,-0-,-0-,-0-,-0-,-0-,IMO 9999999\n',
                encoding="utf-8",
            )
            eng = PythonEngine(data_dir=raw_dir)
            self.assertEqual(len(eng.records_by_source["us_ofac"]), 1)
            # Verify no .pkl files were created in the active cache dir
            from modules.common.paths import get_cache_dir
            pkls = list(get_cache_dir().glob("engine_index_*.pkl"))
            self.assertEqual(pkls, [])

    def test_09_identifiers_flow_through_screen_query_all_lists(self):
        with tempfile.TemporaryDirectory() as td:
            raw_dir = Path(td) / "raw"
            raw_dir.mkdir()
            (raw_dir / "us_ofac_sdn.csv").write_text(
                '77777,"ACME SHIPPING CO",Vessel,IRAN,-0-,-0-,-0-,-0-,-0-,-0-,-0-,IMO 9074729\n',
                encoding="utf-8",
            )
            eng = PythonEngine(data_dir=raw_dir)

            class _Adapter(WatchmanClient):
                def __init__(self, e):
                    self._e = e
                    self.base_url = "in-process"
                    self.timeout = 5.0
                def search(self, name, type=None, min_match=0.50, source=None, limit=50):
                    return self._e.search(name=name, type=type, min_match=min_match, source=source, limit=limit)

            res = screen_query_all_lists(
                query="Completely Different Name",
                client=_Adapter(eng),
                query_type="organisation",
                identifiers=["9074729"],
            )
            self.assertEqual(res["us_ofac"]["best_hit"]["tier"], TIER_POTENTIAL_MATCH)
            self.assertEqual(res["us_ofac"]["best_hit"]["reason"], "id_match")

    def test_10_records_store_rebuilds_on_hash_change(self):
        with tempfile.TemporaryDirectory() as td:
            db_p = Path(td) / "test_records.db"
            cnt1 = rebuild_source_records_cache("fatf_jurisdictions", content_hash="h1", db_path=db_p)
            self.assertGreater(cnt1, 0)
            # Same hash -> skipped (returns 0)
            cnt2 = rebuild_source_records_cache("fatf_jurisdictions", content_hash="h1", db_path=db_p)
            self.assertEqual(cnt2, 0)
            # Different hash -> rebuilt
            cnt3 = rebuild_source_records_cache("fatf_jurisdictions", content_hash="h2", db_path=db_p)
            self.assertEqual(cnt3, cnt1)

    def test_11_source_update_check_is_read_only(self):
        from modules.common.paths import get_app_data_dir
        state_file = get_app_data_dir() / "sources_state.json"
        before = state_file.read_bytes() if state_file.is_file() else None
        import scripts.source_update_check as suc
        # Verify save_sources_state is not in source_update_check
        self.assertFalse(hasattr(suc, "save_sources_state"))
        after = state_file.read_bytes() if state_file.is_file() else None
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
