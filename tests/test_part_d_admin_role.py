"""Tests for administrator role checks and admin-only list imports."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import modules.common.admin_auth as aa
import modules.common.source_manager as sm_mod
from modules.common.source_manager import SourceManager


class TestPartDAdminRole(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp())
        self.db_path = self.tmp_dir / "screening.db"
        self.old_state_env = os.environ.get("CC_SOURCES_STATE_FILE")
        self.old_admins_env = os.environ.get("CC_ADMINS_FILE")
        os.environ["CC_SOURCES_STATE_FILE"] = str(self.tmp_dir / "sources_state.json")
        self.admins_file = self.tmp_dir / "admins.yaml"
        os.environ["CC_ADMINS_FILE"] = str(self.admins_file)

        self.orig_get_file = sm_mod.get_source_file_path
        sm_mod.get_source_file_path = lambda sid: self.tmp_dir / f"{sid}.csv"
        self.patcher_db = patch(
            "modules.reporting.logger.get_db_connection",
            side_effect=lambda: sqlite3.connect(self.db_path),
        )
        self.patcher_db.start()

        self.sm = SourceManager()
        self.sm.state = {}
        self.sm.registry["mock_ofac"] = {
            "id": "mock_ofac",
            "landing_page": "https://ofac.treasury.gov/",
            "expected": {
                "format": "csv",
                "min_bytes": 50,
                "required_columns": ["ent_num", "SDN_Name", "SDN_Type", "Program"],
                "min_records": 5,
            },
        }

    def tearDown(self):
        self.patcher_db.stop()
        sm_mod.get_source_file_path = self.orig_get_file
        if self.old_state_env is None:
            os.environ.pop("CC_SOURCES_STATE_FILE", None)
        else:
            os.environ["CC_SOURCES_STATE_FILE"] = self.old_state_env
        if self.old_admins_env is None:
            os.environ.pop("CC_ADMINS_FILE", None)
        else:
            os.environ["CC_ADMINS_FILE"] = self.old_admins_env
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_non_admin_import_refused_and_logged(self):
        self.admins_file.write_text("admins:\n  - DOMAIN\\other_admin\n", encoding="utf-8")
        csv_data = b"ent_num,SDN_Name,SDN_Type,Program\n" + b"\n".join(
            f"{i},Entity {i},Entity,SDGT".encode("utf-8") for i in range(1, 10)
        )
        with patch.object(aa, "is_file_writable_by_current_user", return_value=False):
            st = aa.get_admin_status(current_user="DOMAIN\\std_user")
            self.assertFalse(st["is_admin"])

            ok, msg = self.sm.import_source_file(
                "mock_ofac",
                csv_data,
                filename="sdn.csv",
                actor="DOMAIN\\std_user",
                is_admin=st["is_admin"],
            )
            self.assertFalse(ok)
            self.assertIn("Administrator privileges required", msg)

        conn = sqlite3.connect(self.db_path)
        rows = conn.execute("SELECT event, message FROM source_events WHERE source='mock_ofac'").fetchall()
        conn.close()
        self.assertTrue(any(ev == "ADMIN_IMPORT_DENIED" for ev, _ in rows))

    def test_02_admin_import_works_validated_and_logged(self):
        self.admins_file.write_text("admins:\n  - DOMAIN\\alice\n", encoding="utf-8")
        valid_csv = b"ent_num,SDN_Name,SDN_Type,Program\n" + b"\n".join(
            f"{i},Entity {i},Entity,SDGT".encode("utf-8") for i in range(1, 10)
        )
        bad_csv = b"bad_col\n1\n"

        with patch.object(aa, "is_file_writable_by_current_user", return_value=False):
            st = aa.get_admin_status(current_user="DOMAIN\\alice")
            self.assertTrue(st["is_admin"])

            # Admins cannot skip validation
            ok_bad, msg_bad = self.sm.import_source_file(
                "mock_ofac",
                bad_csv,
                filename="bad.csv",
                actor="DOMAIN\\alice",
                stated_route="https://ofac.treasury.gov/",
                is_admin=st["is_admin"],
            )
            self.assertFalse(ok_bad)
            self.assertIn("validation failed", msg_bad.lower())

            # Valid import succeeds and logs full provenance
            ok_good, _ = self.sm.import_source_file(
                "mock_ofac",
                valid_csv,
                filename="sdn.csv",
                actor="DOMAIN\\alice",
                stated_route="https://ofac.treasury.gov/sdn.csv",
                is_admin=st["is_admin"],
                rebuild_index=False,
            )
            self.assertTrue(ok_good)
            imp = self.sm.state["mock_ofac"]["last_import"]
            self.assertEqual(imp["user"], "DOMAIN\\alice")
            self.assertEqual(imp["filename"], "sdn.csv")
            self.assertEqual(imp["stated_route"], "https://ofac.treasury.gov/sdn.csv")
            self.assertEqual(imp["validation_result"], "OK")
            self.assertEqual(len(imp["sha256"]), 64)

    def test_03_writable_admins_yaml_disables_admin_with_warning(self):
        self.admins_file.write_text("admins:\n  - DOMAIN\\alice\n", encoding="utf-8")
        with patch.object(aa, "is_file_writable_by_current_user", return_value=True):
            st = aa.get_admin_status(current_user="DOMAIN\\alice")
            self.assertFalse(st["is_admin"])
            self.assertIn("writable", st["warning"].lower())

    def test_04_ownership_uploads_still_work_for_non_admins(self):
        import io
        import openpyxl
        from modules.ownership.importer import parse_ownership_workbook

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Counterparty"
        ws.append(["Field", "Value"])
        ws.append(["Legal Name", "Test Corp"])
        ws2 = wb.create_sheet("Parties")
        ws2.append(["Party ID", "Legal Name", "Type"])
        ws2.append(["P1", "Test Corp", "Company"])
        buf = io.BytesIO()
        wb.save(buf)

        # Non-admin can parse ownership workbook without admin rights
        st = aa.get_admin_status(current_user="DOMAIN\\std_user")
        self.assertFalse(st["is_admin"])
        cp, _, _, _, _ = parse_ownership_workbook(buf.getvalue())
        self.assertIsNotNone(cp)


if __name__ == "__main__":
    unittest.main()
