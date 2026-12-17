"""Tests for resilient format detection, tolerances, and held updates."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import modules.common.resilient_validation as rv
import modules.common.source_manager as sm_mod
from modules.common.source_manager import (
    SourceManager,
    STATE_NOT_CHECKED,
    STATE_OK,
    STATE_UPDATE_HELD,
    save_sources_state,
)


def _make_csv(count: int, include_anchor: bool = True, start_id: int = 1, pad: int = 0) -> bytes:
    lines = ["ent_num,SDN_Name,SDN_Type,Program"]
    for i in range(start_id, start_id + count):
        name = "HAMAS" if (include_anchor and i == start_id) else f"Entity {i}{'X' * pad}"
        lines.append(f"{i},{name},Entity,SDGT")
    return ("\n".join(lines) + "\n").encode("utf-8")


class TestPartBResilientValidation(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp())
        self.old_env = os.environ.get("CC_SOURCES_STATE_FILE")
        os.environ["CC_SOURCES_STATE_FILE"] = str(self.tmp_dir / "sources_state.json")
        self.orig_get_file = sm_mod.get_source_file_path
        sm_mod.get_source_file_path = lambda sid: self.tmp_dir / f"{sid}.csv"

        self.spec = {
            "id": "us_ofac_test",
            "anchor_entries": ["HAMAS"],
            "max_age_days": 7,
            "expected": {
                "format": "csv",
                "min_bytes": 50,
                "max_bytes": 500000,
                "required_columns": ["ent_num", "SDN_Name", "SDN_Type", "Program"],
                "field_aliases": {
                    "ent_num": ["uid", "id"],
                    "SDN_Name": ["entity_name", "full_name"],
                    "SDN_Type": ["kind", "type"],
                    "Program": ["sanctions_program"],
                },
                "min_records": 5,
                "max_count_drop_pct": 10.0,
                "max_size_drop_pct": 30.0,
                "max_removal_pct": 5.0,
                "max_parse_error_pct": 1.0,
            },
        }

    def tearDown(self):
        sm_mod.get_source_file_path = self.orig_get_file
        if self.old_env is None:
            os.environ.pop("CC_SOURCES_STATE_FILE", None)
        else:
            os.environ["CC_SOURCES_STATE_FILE"] = self.old_env
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_csv_replaced_by_xml_same_fields_accepted(self):
        xml_path = self.tmp_dir / "wrong_ext.csv"
        items = "".join(
            f"<sdnEntry><ent_num>{i}</ent_num><SDN_Name>{'HAMAS' if i == 1 else f'Org {i}'}</SDN_Name>"
            f"<SDN_Type>Entity</SDN_Type><Program>SDGT</Program></sdnEntry>"
            for i in range(1, 15)
        )
        xml_path.write_text(f"<sdnList>{items}</sdnList>", encoding="utf-8")
        res = rv.validate_file_resilient(xml_path, self.spec)
        self.assertTrue(res["ok"])
        self.assertFalse(res["hold"])
        self.assertTrue(res["format_changed"])
        self.assertEqual(res["detected_fmt"], "xml")
        self.assertTrue(any("format changed: CSV -> XML, read successfully" in m for m in res["info_messages"]))

    def test_02_reordered_and_aliased_columns_read_correctly(self):
        p = self.tmp_dir / "aliased.csv"
        lines = ["sanctions_program,kind,entity_name,uid"]
        for i in range(1, 12):
            lines.append(f"SDGT,Entity,{'HAMAS' if i == 1 else f'Org {i}'},{i}")
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        res = rv.validate_file_resilient(p, self.spec)
        self.assertTrue(res["ok"])
        self.assertEqual(res["record_count"], 11)

    def test_03_missing_required_field_held(self):
        p = self.tmp_dir / "missing_col.csv"
        p.write_text("ent_num,SDN_Name,SDN_Type\n1,HAMAS,Entity\n2,Org,Entity\n" * 4, encoding="utf-8")
        res = rv.validate_file_resilient(p, self.spec)
        self.assertFalse(res["ok"])
        self.assertTrue(res["hold"])
        self.assertIn("Program", res["reason"])

    def test_04_count_and_size_increase_never_holds(self):
        prev = self.tmp_dir / "prev.csv"
        prev.write_bytes(_make_csv(20))
        nxt = self.tmp_dir / "nxt.csv"
        nxt.write_bytes(_make_csv(30, pad=20))  # +50% count, >60% size
        res = rv.validate_file_resilient(
            nxt, self.spec, prev_file=prev, last_good_count=20, last_good_size=prev.stat().st_size
        )
        self.assertTrue(res["ok"])
        self.assertFalse(res["hold"])
        self.assertTrue(any("+10 records" in m for m in res["info_messages"]))

    def test_05_count_drop_size_drop_and_ceiling_held(self):
        prev = self.tmp_dir / "prev.csv"
        prev.write_bytes(_make_csv(20, pad=50))
        prev_sz = prev.stat().st_size

        # Count -30% -> held
        drop_cnt = self.tmp_dir / "drop_cnt.csv"
        drop_cnt.write_bytes(_make_csv(14, pad=90))  # keep size similar
        res1 = rv.validate_file_resilient(drop_cnt, self.spec, last_good_count=20, last_good_size=prev_sz)
        self.assertTrue(res1["hold"])
        self.assertIn("record count fell", res1["reason"])

        # Size -50% -> held
        drop_sz = self.tmp_dir / "drop_sz.csv"
        drop_sz.write_bytes(_make_csv(20, pad=0))
        res2 = rv.validate_file_resilient(drop_sz, self.spec, last_good_count=20, last_good_size=prev_sz)
        self.assertTrue(res2["hold"])
        self.assertIn("file size fell", res2["reason"])

        # Over safety ceiling -> held
        big = self.tmp_dir / "big.csv"
        big.write_bytes(_make_csv(10, pad=60000))  # > 500,000 bytes ceiling in test spec
        res3 = rv.validate_file_resilient(big, self.spec)
        self.assertTrue(res3["hold"])
        self.assertIn("file unusually large: review", res3["reason"])

    def test_06_anchor_entry_missing_held(self):
        p = self.tmp_dir / "no_anchor.csv"
        p.write_bytes(_make_csv(15, include_anchor=False))
        res = rv.validate_file_resilient(p, self.spec)
        self.assertTrue(res["hold"])
        self.assertIn("HAMAS", res["reason"])

    def test_07_large_removal_held_unless_confirmed_by_notice(self):
        prev = self.tmp_dir / "prev.csv"
        prev.write_bytes(_make_csv(20, start_id=1))
        nxt = self.tmp_dir / "nxt.csv"
        # Same total count (20), but 5 records (25%) replaced with new IDs
        lines = ["ent_num,SDN_Name,SDN_Type,Program", "1,HAMAS,Entity,SDGT"]
        for i in range(6, 25):
            lines.append(f"{i},Entity {i},Entity,SDGT")
        nxt.write_text("\n".join(lines) + "\n", encoding="utf-8")

        res_unconfirmed = rv.validate_file_resilient(
            nxt, self.spec, prev_file=prev, last_good_count=20, last_good_size=prev.stat().st_size, notice_confirmed=False
        )
        self.assertTrue(res_unconfirmed["hold"])
        self.assertIn("removed", res_unconfirmed["reason"])

        res_confirmed = rv.validate_file_resilient(
            nxt, self.spec, prev_file=prev, last_good_count=20, last_good_size=prev.stat().st_size, notice_confirmed=True
        )
        self.assertTrue(res_confirmed["ok"])
        self.assertFalse(res_confirmed["hold"])

    def test_08_ofac_checksum_mismatch_rejected(self):
        p = self.tmp_dir / "sdn.csv"
        p.write_bytes(_make_csv(15))
        res = rv.validate_file_resilient(p, self.spec, expected_sha256="0" * 64)
        self.assertTrue(res["reject"])
        self.assertFalse(res["ok"])
        self.assertIn("checksum mismatch", res["reason"].lower())

    def test_09_held_update_uses_last_good_and_expires_to_not_checked(self):
        sm = SourceManager()
        sm.registry["us_ofac_test"] = self.spec
        cur = sm_mod.get_source_file_path("us_ofac_test")
        cur.write_bytes(_make_csv(20))
        sm.state = {
            "us_ofac_test": {
                "id": "us_ofac_test",
                "state": STATE_UPDATE_HELD,
                "publication_date": "2026-12-09",
                "last_verified_at": (datetime.now(timezone.utc) - timedelta(days=10)).isoformat(),
                "held_update": {
                    "held_at": (datetime.now(timezone.utc) - timedelta(days=10)).isoformat(),
                    "reason": "count fell",
                },
            }
        }
        save_sources_state(sm.state)
        st = sm.get_source_state("us_ofac_test")
        self.assertEqual(st["state"], STATE_NOT_CHECKED)
        self.assertTrue(cur.is_file())

    def test_10_mutation_disable_count_drop_check_fails(self):
        p = self.tmp_dir / "drop.csv"
        p.write_bytes(_make_csv(10))
        res = rv.validate_file_resilient(p, self.spec, last_good_count=20)
        self.assertTrue(res["hold"], "Count drop > 10% must hold")
        # If max_count_drop_pct is mutated to 100 (disabling count-drop check), it fails to hold
        mut_spec = dict(self.spec)
        mut_spec["expected"] = dict(self.spec["expected"], max_count_drop_pct=100.0)
        res_mut = rv.validate_file_resilient(p, mut_spec, last_good_count=20)
        self.assertFalse(res_mut["hold"])


if __name__ == "__main__":
    unittest.main()
