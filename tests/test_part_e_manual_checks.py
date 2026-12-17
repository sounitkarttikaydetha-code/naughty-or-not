"""Tests for scheduled manual checks (Part E)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import modules.common.manual_checks as mc
import modules.common.source_manager as sm_mod
from modules.common.source_manager import (
    SourceManager,
    STATE_NOT_CHECKED,
    STATE_OK,
    STATE_STALE,
    save_sources_state,
)


class TestPartEManualChecks(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp())
        self.db_path = self.tmp_dir / "screening.db"
        self.old_state_env = os.environ.get("CC_SOURCES_STATE_FILE")
        os.environ["CC_SOURCES_STATE_FILE"] = str(self.tmp_dir / "sources_state.json")
        self.orig_get_file = sm_mod.get_source_file_path
        sm_mod.get_source_file_path = lambda sid: self.tmp_dir / f"{sid}.json"
        self.patcher_db = patch(
            "modules.reporting.logger.get_db_connection",
            side_effect=lambda: sqlite3.connect(self.db_path),
        )
        self.patcher_db.start()

    def tearDown(self):
        self.patcher_db.stop()
        sm_mod.get_source_file_path = self.orig_get_file
        if self.old_state_env is None:
            os.environ.pop("CC_SOURCES_STATE_FILE", None)
        else:
            os.environ["CC_SOURCES_STATE_FILE"] = self.old_state_env
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_reminder_when_due_and_no_change_resets_due_date(self):
        past_due = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        ok, _, chk = mc.assign_manual_check(
            "fatf_jurisdictions",
            assignee="DOMAIN\\analyst1",
            frequency="weekly",
            what_to_check="Check FATF plenary statement",
            actor="DOMAIN\\admin1",
            is_admin=True,
            due_at=past_due,
        )
        self.assertTrue(ok)
        due = mc.get_due_checks_for_user("DOMAIN\\analyst1")
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["id"], chk["id"])

        ok_done, _ = mc.complete_manual_check(chk["id"], "no_change", note="Verified unchanged", actor="DOMAIN\\analyst1")
        self.assertTrue(ok_done)
        self.assertEqual(mc.get_due_checks_for_user("DOMAIN\\analyst1"), [])

    def test_02_update_found_alerts_administrators(self):
        past_due = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        _, _, chk = mc.assign_manual_check(
            "faa_iasa",
            assignee="DOMAIN\\analyst1",
            frequency="monthly",
            what_to_check="Check FAA IASA category changes",
            actor="DOMAIN\\admin1",
            is_admin=True,
            due_at=past_due,
        )
        ok_uf, msg_uf = mc.complete_manual_check(chk["id"], "update_found", note="New Category 2 country", actor="DOMAIN\\analyst1")
        self.assertTrue(ok_uf)
        self.assertIn("administrators alerted", msg_uf.lower())

        checks = mc.load_manual_checks()
        self.assertTrue(checks[0]["update_alert_pending"])

    def test_03_overdue_turns_amber_and_past_max_age_turns_not_checked(self):
        sm = SourceManager()
        sm.registry["faa_iasa_test"] = {
            "id": "faa_iasa_test",
            "max_age_days": 7,
            "expected": {"format": "json"},
        }
        sm_mod.get_source_file_path("faa_iasa_test").write_text("{}", encoding="utf-8")
        sm.state["faa_iasa_test"] = {
            "id": "faa_iasa_test",
            "state": STATE_OK,
            "last_verified_at": datetime.now(timezone.utc).isoformat(),
        }
        save_sources_state(sm.state)

        # 2 days overdue -> amber (STALE)
        due_2d = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        mc.assign_manual_check("faa_iasa_test", "DOMAIN\\analyst1", "weekly", "Check FAA", "DOMAIN\\admin", True, due_at=due_2d)
        st_amber = sm.get_source_state("faa_iasa_test")
        self.assertEqual(st_amber["state"], STATE_STALE)
        self.assertIn("overdue", st_amber["note"].lower())

        # 10 days overdue (> 7 max_age_days) -> NOT_CHECKED
        checks = mc.load_manual_checks()
        checks[0]["next_due_at"] = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
        mc.save_manual_checks(checks)
        st_nc = sm.get_source_state("faa_iasa_test")
        self.assertEqual(st_nc["state"], STATE_NOT_CHECKED)

    def test_04_others_cannot_complete_someone_elses_check_and_non_admin_cannot_assign(self):
        ok_na, _, _ = mc.assign_manual_check("faa_iasa", "DOMAIN\\a", "weekly", "Check", "DOMAIN\\std", is_admin=False)
        self.assertFalse(ok_na)

        _, _, chk = mc.assign_manual_check("faa_iasa", "DOMAIN\\alice", "weekly", "Check", "DOMAIN\\admin", is_admin=True)
        ok_other, msg_other = mc.complete_manual_check(chk["id"], "no_change", actor="DOMAIN\\bob")
        self.assertFalse(ok_other)
        self.assertIn("Only DOMAIN\\alice", msg_other)


if __name__ == "__main__":
    unittest.main()
