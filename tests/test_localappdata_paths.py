"""Test for %LOCALAPPDATA% path fallback and safe one-time migration (Finding A-10 / T21 Part 5A)."""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.common.paths import (
    get_app_data_dir,
    get_last_migration_error,
    migrate_legacy_data_dir,
)
from modules.reporting.logger import _get_base_data_dir
from modules.reporting.generator import _get_reports_dir


class TestLocalAppDataFallback(unittest.TestCase):
    def test_frozen_fallback_to_localappdata(self):
        """When sys.frozen is True, base dirs should fall back to %LOCALAPPDATA%\\ClearanceCheck."""
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(sys, "frozen", True, create=True), \
                 patch.dict("os.environ", {"LOCALAPPDATA": tmp}, clear=False):
                base_dir = _get_base_data_dir()
                reports_dir = _get_reports_dir()
                self.assertEqual(base_dir, Path(tmp) / "ClearanceCheck")
                self.assertEqual(reports_dir, Path(tmp) / "ClearanceCheck" / "reports")

    def test_one_time_migration_copy_and_verify(self):
        """Legacy NaughtyOrNot data is copied, SHA-256 + SQLite verified, and old dir preserved."""
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = Path(tmp) / "NaughtyOrNot"
            new_dir = Path(tmp) / "ClearanceCheck"
            (old_dir / "logs").mkdir(parents=True, exist_ok=True)
            (old_dir / "settings.json").write_text('{"theme": "light"}', encoding="utf-8")

            db_path = old_dir / "logs" / "screening.db"
            con = sqlite3.connect(str(db_path))
            con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, val TEXT);")
            con.execute("INSERT INTO t (val) VALUES ('ok');")
            con.commit()
            con.close()

            with patch.object(sys, "frozen", True, create=True), \
                 patch.dict("os.environ", {"LOCALAPPDATA": tmp}, clear=False):
                resolved = get_app_data_dir()

            self.assertEqual(resolved, new_dir)
            self.assertIsNone(get_last_migration_error())
            self.assertTrue((new_dir / "settings.json").is_file())
            self.assertTrue((new_dir / "logs" / "screening.db").is_file())
            self.assertTrue((old_dir / "settings.json").is_file())  # old dir never deleted
            self.assertTrue((old_dir / ".migrated_to_clearancecheck").is_file())
            self.assertTrue((new_dir / ".migrated_from_naughty_or_not").is_file())

    def test_migration_error_falls_back_to_old_dir(self):
        """If migration fails, it falls back to NaughtyOrNot and records an IT-copyable error."""
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = Path(tmp) / "NaughtyOrNot"
            new_dir = Path(tmp) / "ClearanceCheck"
            old_dir.mkdir(parents=True, exist_ok=True)
            (old_dir / "settings.json").write_text("{}", encoding="utf-8")

            with patch("modules.common.paths.shutil.copy2", side_effect=PermissionError("disk full")):
                resolved = migrate_legacy_data_dir(old_dir, new_dir)

            self.assertEqual(resolved, old_dir)
            err = get_last_migration_error()
            self.assertIsNotNone(err)
            self.assertIn("disk full", err)


if __name__ == "__main__":
    unittest.main()
