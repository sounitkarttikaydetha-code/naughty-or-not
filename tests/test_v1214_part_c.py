"""Tests for Part C consolidated entity profiles (C1-C6)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from modules.screening.profiles import (
    build_consolidated_profiles,
    categorize_ownership_link,
    check_address_matches,
    record_history_event,
)


def _hit(src, sid, name, tier="POTENTIAL_MATCH", score=0.95, matched_name=None, raw_fields=None, addresses=None, alt_names=None, orig_script=None):
    ent = {
        "name": name,
        "sourceList": src,
        "sourceID": sid,
        "entityType": "organisation" if src in ("uk_csl", "eu_csl") and "energy" in name.lower() else "person",
        "addresses": addresses or [],
        "raw_fields": dict(raw_fields or {}),
        "sourceData": {"remarks": (raw_fields or {}).get("remarks", "")},
    }
    if alt_names:
        ent["person"] = {"name": name, "altNames": alt_names}
    if orig_script:
        ent["NAME_ORIGINAL_SCRIPT"] = orig_script
    return {
        "source_list": src,
        "source_id": sid,
        "primary_name": name,
        "matched_name": matched_name or name,
        "tier": tier,
        "score": score,
        "entity_type": ent["entityType"],
        "program": f"{src}_prog",
        "entity": ent,
    }


class TestConsolidatedProfiles(unittest.TestCase):
    def test_c1_nayara_merges_uk_and_eu_via_cin_and_keeps_grades(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "hist.db"
            results = {
                "uk_csl": {"red_hits": [_hit("uk_csl", "RUS3065", "Nayara Energy Limited", raw_fields={"registration_no": "U11100GJ1989PLC032116"})]},
                "eu_csl": {"red_hits": [_hit("eu_csl", "177387", "NAYARA ENERGY LIMITED", raw_fields={"remarks": "CIN U11100GJ1989PLC032116"})]},
            }
            profs = build_consolidated_profiles(results, history_db_path=db)
            self.assertEqual(len(profs), 1)
            p = profs[0]
            self.assertEqual(set(p["listed_on"]), {"UK", "EU"})
            self.assertEqual(p["per_list_grades"]["UK"], "POTENTIAL_MATCH")
            self.assertEqual(p["per_list_grades"]["EU"], "POTENTIAL_MATCH")
            self.assertTrue(any("U11100GJ1989PLC032116" in str(e["value"]) for e in p["merge_evidence"]))

    def test_c1_same_name_without_strong_id_never_merges_and_conflict_splits(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "hist.db"
            # Two same-name persons with no shared ID or DOB stay separate
            results = {
                "us_ofac": {"red_hits": [_hit("us_ofac", "101", "Ivan Petrov", raw_fields={"dob": "1975-01-01"})]},
                "uk_csl": {"red_hits": [_hit("uk_csl", "202", "Ivan Petrov", raw_fields={"dob": "1988-05-05"})]},
            }
            profs = build_consolidated_profiles(results, history_db_path=db)
            self.assertEqual(len(profs), 2)

            # Auto-split detection when previously merged record loses shared ID
            r1 = {"us_ofac": {"red_hits": [_hit("us_ofac", "301", "Alpha Entity", raw_fields={"imo": "9239458"})]},
                  "uk_csl": {"red_hits": [_hit("uk_csl", "302", "Alpha Entity", raw_fields={"imo": "9239458"})]}}
            p_merged = build_consolidated_profiles(r1, history_db_path=db)
            self.assertEqual(len(p_merged), 1)

            r2 = {"us_ofac": {"red_hits": [_hit("us_ofac", "301", "Alpha Entity", raw_fields={"imo": "9239458"})]},
                  "uk_csl": {"red_hits": [_hit("uk_csl", "302", "Alpha Entity", raw_fields={"imo": "9321483"})]}}
            p_split = build_consolidated_profiles(r2, history_db_path=db)
            self.assertEqual(len(p_split), 2)
            self.assertTrue(any(ev["change_type"] == "split" for p in p_split for ev in p["history"]))

    def test_c2_aliases_native_script_linked_parties_and_ownership(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "hist.db"
            results = {
                "us_ofac": {
                    "red_hits": [
                        _hit(
                            "us_ofac",
                            "501",
                            "Viktor Bout",
                            alt_names=["Viktor Anatolyevich Bout", "Виктор Бут"],
                            raw_fields={"alt_types": "weak aka", "remarks": "Linked To: Air Cess;"},
                            orig_script="Виктор Анатольевич Бут",
                        )
                    ]
                }
            }
            ol = [categorize_ownership_link(60.0, False, "2026-12-10", "Demo Holdings Ltd")]
            profs = build_consolidated_profiles(results, ownership_links=ol, history_db_path=db)
            self.assertEqual(len(profs), 1)
            p = profs[0]
            self.assertTrue(p["aliases"]["weak"])
            self.assertTrue(len(p["native_script_names"]) >= 1)
            self.assertEqual(p["linked_parties"][0]["name"], "Air Cess")
            self.assertEqual(p["ownership_links"][0]["category"], "majority owned (>=50%)")
            self.assertIn("from your ownership check of 2026-12-10, Demo Holdings Ltd", p["ownership_links"][0]["label"])

    def test_c3_history_updated_flag_and_removed_notice(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "hist.db"
            record_history_event("us_ofac", "701", "amended", "Address updated", change_date="2026-12-15", db_path=db)
            record_history_event("eu_csl", "701", "removed", "Delisted", change_date="2026-12-16", db_path=db)
            results = {
                "us_ofac": {"red_hits": [_hit("us_ofac", "701", "Test Entity", raw_fields={"passport": "P999111"})]},
                "eu_csl": {"red_hits": [_hit("eu_csl", "701", "Test Entity", raw_fields={"passport": "P999111"})]},
            }
            profs = build_consolidated_profiles(results, last_screened_at="2026-12-10", history_db_path=db)
            self.assertEqual(len(profs), 1)
            p = profs[0]
            self.assertTrue(p["updated_since_last_screening"])
            self.assertIn("Previously listed on EU, removed on 2026-12-16", p["removed_notices"])

    def test_c4_secondary_identifier_support_and_all_conflict_label(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "hist.db"
            results = {
                "us_ofac": {
                    "red_hits": [
                        _hit("us_ofac", "801", "Ali Hassan", raw_fields={"dob": "1970-02-02", "nationality": "Syria", "passport": "SY123456"})
                    ]
                }
            }
            # Matching identifiers
            p_match = build_consolidated_profiles(
                results,
                entered_identifiers={"dob": "1970-02-02", "nationality": "Syria", "id": "SY123456"},
                history_db_path=db,
            )[0]
            self.assertEqual(p_match["identifier_support"]["fields"]["dob"], "Match")
            self.assertEqual(p_match["identifier_support"]["fields"]["id"], "Match")
            self.assertFalse(p_match["identifier_support"]["all_entered_conflict"])

            # All entered identifiers conflict -> labelled, not hidden
            p_conf = build_consolidated_profiles(
                results,
                entered_identifiers={"dob": "1995-09-09", "nationality": "India", "id": "IN999999"},
                history_db_path=db,
            )[0]
            self.assertTrue(p_conf["identifier_support"]["all_entered_conflict"])
            self.assertEqual(
                p_conf["identifier_support"]["suggested_label"],
                "Suggested: not a match (identifiers differ). Review required.",
            )
            self.assertEqual(p_conf["highest_tier"], "POTENTIAL_MATCH")

    def test_c5_address_match_is_information_only(self):
        recs = {
            "us_csl": [
                {
                    "name": "Target Logistics LLC",
                    "sourceID": "CSL-99",
                    "addresses": ["45 Harbour View Road, Dubai, UAE"],
                    "raw_fields": {},
                }
            ]
        }
        flags = check_address_matches("45 Harbour View Road, Dubai", recs)
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0]["tier"], "INFORMATION")
        self.assertIn("Shares an address with Target Logistics LLC", flags[0]["message"])


if __name__ == "__main__":
    unittest.main()
