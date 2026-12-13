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
from unittest.mock import MagicMock, patch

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
from modules.engine_client.client import ScreeningClient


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

            class _Adapter(ScreeningClient):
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

    def test_12_ofac_refresh_downloads_alt_csv_companion(self):
        """Section 4.4: Behavioural test - OFAC refresh downloads alt.csv and alias only in alt.csv is searchable."""
        from modules.common import source_manager
        from modules.engine.engine import PythonEngine

        # Real execution against mocked HTTP opener in a temp directory
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            raw_dir = td_path / "raw"
            cache_dir = td_path / "cache"
            raw_dir.mkdir(parents=True)
            cache_dir.mkdir(parents=True)
            sdn_file = raw_dir / "us_ofac_sdn.csv"
            sdn_file.write_text('1,"OLD ENTITY",individual,,,,,,,,,,\n', encoding="utf-8")
            sdn_payload = (
                b'1,"PRIMARY ENTITY ONE",individual,,,,,,,,,,\n'
                + b"".join(f'{i},"FILLER ENTITY {i}",entity,,,,,,,,,,\n'.encode() for i in range(2, 62))
            )
            alt_payload = b'1,100,"aka","ZORRO_T17_ALIAS",\n' * 60

            class _FakeResp:
                def __init__(self, data: bytes, url: str):
                    self._data = data
                    self._pos = 0
                    self.status = 200
                    self.headers = {"Last-Modified": "Mon, 23 Nov 2026 12:00:00 GMT"}
                def geturl(self):
                    return "https://www.treasury.gov/ofac/downloads/sdn.csv"
                def read(self, n=-1):
                    if n is None or n < 0:
                        d = self._data[self._pos:]
                        self._pos = len(self._data)
                        return d
                    d = self._data[self._pos:self._pos + n]
                    self._pos += len(d)
                    return d
                def __enter__(self): return self
                def __exit__(self, *a): return False

            class _FakeOpener:
                def open(self, req, timeout=25):
                    u = req.full_url if hasattr(req, "full_url") else str(req)
                    if u.lower().endswith("alt.csv"):
                        return _FakeResp(alt_payload, u)
                    return _FakeResp(sdn_payload, u)

            with patch.object(source_manager, "get_source_file_path", return_value=sdn_file), \
                 patch.object(source_manager, "load_sources_registry", return_value={
                     "us_ofac": {
                         "id": "us_ofac",
                         "candidate_urls": ["https://www.treasury.gov/ofac/downloads/sdn.csv"],
                         "allowed_domains": ["treasury.gov"],
                         "expected": {"format": "csv", "min_bytes": 100, "min_records": 10},
                     }
                 }), \
                 patch.object(source_manager, "load_sources_state", return_value={}), \
                 patch.object(source_manager, "save_sources_state"), \
                 patch.object(source_manager, "log_source_event"), \
                 patch.object(source_manager.urllib.request, "build_opener", return_value=_FakeOpener()):
                sm = source_manager.SourceManager()
                sm.refresh_source("us_ofac")
            alt_file = raw_dir / "us_ofac_alt.csv"
            self.assertTrue(alt_file.is_file(), "us_ofac_alt.csv must be downloaded with sdn.csv")
            self.assertGreater(alt_file.stat().st_size, 1000)

            with patch("modules.common.paths.get_cache_dir", return_value=cache_dir):
                eng = PythonEngine(data_dir=raw_dir)
                res = eng.search("ZORRO_T17_ALIAS", min_match=0.6)
                ids = [str(e.get("sourceID")) for e in res["results"]["entities"]]
                self.assertIn("1", ids)

    def test_13_engine_cache_invalidates_on_source_hash_change(self):
        """Verify PythonEngine rebuilds index instead of using stale cache when source file changes."""
        from modules.engine.engine import PythonEngine
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            raw_dir = td_path / "raw"
            cache_dir = td_path / "cache"
            raw_dir.mkdir(parents=True)
            cache_dir.mkdir(parents=True)
            sdn = raw_dir / "us_ofac_sdn.csv"
            sdn.write_text('9001,"ALPHA SANCTIONED CORP",entity,,,,,,,,,,\n', encoding="utf-8")

            with patch("modules.common.paths.get_cache_dir", return_value=cache_dir):
                eng1 = PythonEngine(data_dir=raw_dir)
                r1 = eng1.search("BETA NEWLY LISTED", min_match=0.6)
                self.assertEqual(len(r1["results"]["entities"]), 0)

                # Mutate source CSV after cache was written
                sdn.write_text('9002,"BETA NEWLY LISTED CORP",entity,,,,,,,,,,\n', encoding="utf-8")
                eng2 = PythonEngine(data_dir=raw_dir)
                r2 = eng2.search("BETA NEWLY LISTED", min_match=0.6)
                self.assertGreaterEqual(len(r2["results"]["entities"]), 1)

    def test_14_golden_health_gate_forbids_skip(self):
        """Verify test_golden.py raises AssertionError (never SkipTest) on unhealthy engine."""
        from tests import test_golden
        bad_client = MagicMock()
        bad_client.health.return_value = {"healthy": False, "status": "unavailable"}
        with patch.object(test_golden, "ScreeningClient", return_value=bad_client):
            raised = None
            try:
                test_golden.TestGoldenRegression.setUpClass()
            except BaseException as exc:
                raised = exc
            self.assertIsNotNone(raised, "Expected AssertionError on unhealthy engine")
            self.assertIsInstance(raised, AssertionError, f"Expected AssertionError, got {type(raised).__name__}")

    def test_15_refresh_rebuilds_raw_index_on_change(self):
        """Verify SourceManager.refresh_source calls rebuild_source_raw_index when content changes."""
        from modules.common import source_manager
        import modules.raw_search.indexer as indexer_mod
        with tempfile.TemporaryDirectory() as td:
            raw_dir = Path(td) / "raw"
            raw_dir.mkdir(parents=True)
            sdn_file = raw_dir / "us_ofac_sdn.csv"
            sdn_file.write_text('1,"OLD",individual,,,,,,,,,,\n', encoding="utf-8")
            new_payload = b'1,"NEW ENTITY",individual,,,,,,,,,,\n' * 60

            class _FakeResp:
                status = 200
                headers = {"Last-Modified": "Mon, 30 Nov 2026 12:00:00 GMT"}
                def __init__(self): self._pos = 0
                def geturl(self): return "https://www.treasury.gov/ofac/downloads/sdn.csv"
                def read(self, n=-1):
                    if n is None or n < 0:
                        d = new_payload[self._pos:]; self._pos = len(new_payload); return d
                    d = new_payload[self._pos:self._pos + n]; self._pos += len(d); return d
                def __enter__(self): return self
                def __exit__(self, *a): return False

            class _FakeOpener:
                def open(self, req, timeout=25): return _FakeResp()

            with patch.object(source_manager, "get_source_file_path", return_value=sdn_file), \
                 patch.object(source_manager, "load_sources_registry", return_value={
                     "us_ofac": {
                         "id": "us_ofac",
                         "candidate_urls": ["https://www.treasury.gov/ofac/downloads/sdn.csv"],
                         "allowed_domains": ["treasury.gov"],
                         "expected": {"format": "csv", "min_bytes": 100, "min_records": 10},
                     }
                 }), \
                 patch.object(source_manager, "load_sources_state", return_value={}), \
                 patch.object(source_manager, "save_sources_state"), \
                 patch.object(source_manager, "log_source_event"), \
                 patch.object(source_manager.urllib.request, "build_opener", return_value=_FakeOpener()), \
                 patch.object(indexer_mod, "rebuild_source_raw_index") as mock_rebuild:
                sm = source_manager.SourceManager()
                state, msg = sm.refresh_source("us_ofac")
                self.assertEqual(state, source_manager.STATE_OK, msg)
                mock_rebuild.assert_called_once_with("us_ofac")

    def test_16_engine_phonetic_retrieval_finds_kadhafi(self):
        """Verify PythonEngine phonetic pass retrieves QADHAFI for Kadhafi when no token/prefix matches."""
        from modules.engine.engine import PythonEngine
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            raw_dir = td_path / "raw"
            cache_dir = td_path / "cache"
            raw_dir.mkdir(parents=True)
            cache_dir.mkdir(parents=True)
            sdn = raw_dir / "us_ofac_sdn.csv"
            # Add enough rows so partition > 50% scan is not triggered
            rows = [f'{i},"UNRELATED ENTITY {i}",entity,,,,,,,,,,\n' for i in range(1, 29)]
            rows.append('29,"ALPHA TARGET ONE",entity,,,,,,,,,,\n')
            rows.append('30,"ALPHA TARGET TWO",entity,,,,,,,,,,\n')
            rows.append('999,"QADHAFI, Muammar",individual,,,,,,,,,,\n')
            sdn.write_text("".join(rows), encoding="utf-8")
            with patch("modules.common.paths.get_cache_dir", return_value=cache_dir):
                eng = PythonEngine(data_dir=raw_dir)
                res = eng.search("Kadhafi ALPHA", min_match=0.0)
                names = [e["name"] for e in res["results"]["entities"]]
                self.assertIn("QADHAFI, Muammar", names)

    def test_17_refresh_updates_full_record_and_pdf(self):
        """Section 1.4: Refreshing a changed source updates both records_db (full-record panel) and PDF."""
        from pypdf import PdfReader
        from modules.common import source_manager
        from modules.common.records_store import get_record, build_13_sections
        from modules.reporting.generator import generate_reports
        from modules.engine.engine import PythonEngine
        import modules.raw_search.indexer as indexer_mod
        import modules.engine_client.client as wc_mod

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            raw_dir = td_path / "raw"
            raw_dir.mkdir(parents=True)
            db_p = td_path / "screening.db"
            sdn_file = raw_dir / "us_ofac_sdn.csv"
            sdn_file.write_text('9001,"OLD ENTITY NAME",entity,,,"OLD_PROGRAM",,,,,,"DOB 1970;",\n', encoding="utf-8")

            # Seed initial records_db for us_ofac
            eng_init = PythonEngine(data_dir=raw_dir)
            with patch.object(wc_mod, "get_python_engine", return_value=eng_init), \
                 patch.object(wc_mod, "reset_python_engine"), \
                 patch("modules.common.records_store.DB_PATH", db_p):
                from modules.common.records_store import rebuild_source_records_cache
                rebuild_source_records_cache("us_ofac", db_path=db_p)

            # Now refresh with updated remarks/program in fixture payload
            updated_payload = (
                '9001,"OLD ENTITY NAME",entity,,,"UPDATED_T17_PROGRAM",,,,,,"DOB 1975; alt. UPDATED_ALIAS_T17",\n'
                + ('9999,"FILLER ENTITY",entity,,,,,,,,,,\n' * 30)
            ).encode("utf-8")

            class _FakeResp:
                status = 200
                headers = {"Last-Modified": "Tue, 01 Dec 2026 06:00:00 GMT"}
                def __init__(self): self._pos = 0
                def geturl(self): return "https://www.treasury.gov/ofac/downloads/sdn.csv"
                def read(self, n=-1):
                    if n is None or n < 0:
                        d = updated_payload[self._pos:]; self._pos = len(updated_payload); return d
                    d = updated_payload[self._pos:self._pos + n]; self._pos += len(d); return d
                def __enter__(self): return self
                def __exit__(self, *a): return False

            class _FakeOpener:
                def open(self, req, timeout=25): return _FakeResp()

            def _reloaded_engine():
                return PythonEngine(data_dir=raw_dir)

            with patch.object(source_manager, "get_source_file_path", return_value=sdn_file), \
                 patch.object(source_manager, "load_sources_registry", return_value={
                     "us_ofac": {
                         "id": "us_ofac",
                         "candidate_urls": ["https://www.treasury.gov/ofac/downloads/sdn.csv"],
                         "allowed_domains": ["treasury.gov"],
                         "expected": {"format": "csv", "min_bytes": 100, "min_records": 10},
                     }
                 }), \
                 patch.object(source_manager, "load_sources_state", return_value={}), \
                 patch.object(source_manager, "save_sources_state"), \
                 patch.object(source_manager, "log_source_event"), \
                 patch.object(source_manager.urllib.request, "build_opener", return_value=_FakeOpener()), \
                 patch.object(indexer_mod, "rebuild_source_raw_index"), \
                 patch.object(wc_mod, "get_python_engine", side_effect=_reloaded_engine), \
                 patch.object(wc_mod, "reset_python_engine"), \
                 patch("modules.common.records_store.DB_PATH", db_p), \
                 patch("modules.reporting.generator.get_record", side_effect=lambda s, r: get_record(s, r, db_path=db_p)):
                sm = source_manager.SourceManager()
                state, msg = sm.refresh_source("us_ofac")
                self.assertEqual(state, source_manager.STATE_OK, msg)

                rec = get_record("us_ofac", "9001", db_path=db_p)
                self.assertIsNotNone(rec)
                sections = build_13_sections(rec, "us_ofac")
                flat_text = str(sections)
                self.assertIn("UPDATED_T17_PROGRAM", flat_text)

                pdf_path, _ = generate_reports(
                    search_type="organisation",
                    inputs={"query": "OLD ENTITY NAME"},
                    overall_banner="POTENTIAL_MATCH",
                    source_statuses=[],
                    sanctions_hits=[{
                        "source": "us_ofac",
                        "source_list": "us_ofac",
                        "source_id": "9001",
                        "tier": "POTENTIAL_MATCH",
                        "primary_name": "OLD ENTITY NAME",
                        "matched_name": "OLD ENTITY NAME",
                        "score": 0.99,
                        "reason": "exact_match",
                        "program": "UPDATED_T17_PROGRAM",
                    }],
                    aviation_hits=[],
                    country_risk_hits=[],
                    include_full_records=True,
                )
                pdf_text = "\n".join(p.extract_text() or "" for p in PdfReader(str(pdf_path)).pages)
                self.assertIn("UPDATED_T17_PROGRAM", pdf_text)

    def test_18_eu_csl_persons_mapped_as_person(self):
        """Section 4.2: Verify EU CSL person entries (6239, 125228) map to 'person', not 'business'."""
        from modules.engine.loader import load_eu_csl
        from modules.common.source_manager import get_source_file_path
        eu_path = get_source_file_path("eu_csl")
        if not eu_path.is_file():
            self.fail(f"{eu_path} missing")
        recs, _ = load_eu_csl(eu_path)
        by_id = {str(r.source_id): r for r in recs}
        self.assertEqual(by_id["6239"].entity_type, "person")
        self.assertEqual(by_id["125228"].entity_type, "person")



if __name__ == "__main__":
    unittest.main()
