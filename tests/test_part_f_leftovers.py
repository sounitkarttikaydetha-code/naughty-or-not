"""Tests for leftover cleanups (Watchman compose removal, launcher, deliverables version)."""

from __future__ import annotations

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent.parent


class TestPartFLeftovers(unittest.TestCase):
    def test_01_no_root_docker_compose_or_moov_watchman_in_shipped_files(self):
        self.assertFalse((ROOT / "docker-compose.yml").exists(), "Root docker-compose.yml must be removed")
        for folder in ("app", "modules", "config", "installer"):
            for p in (ROOT / folder).rglob("*"):
                if p.is_file() and p.suffix in (".py", ".yaml", ".yml", ".iss", ".txt", ".bat", ".spec"):
                    txt = p.read_text(encoding="utf-8", errors="ignore").lower()
                    self.assertNotIn("moov/watchman", txt, f"moov/watchman found in {p}")
        for p in ROOT.iterdir():
            if p.is_file() and p.suffix in (".py", ".yaml", ".yml", ".bat", ".md"):
                txt = p.read_text(encoding="utf-8", errors="ignore").lower()
                self.assertNotIn("moov/watchman", txt, f"moov/watchman found in root file {p.name}")

    def test_02_run_app_bat_cleaned(self):
        bat = (ROOT / "scripts" / "run_app.bat").read_text(encoding="utf-8")
        self.assertNotIn("WAIT_WATCHMAN", bat)
        self.assertNotIn("Naughty or not", bat)
        self.assertIn("Clearance Check", bat)

    def test_03_deliverables_version_not_hardcoded_v123(self):
        bd = (ROOT / "scripts" / "dev" / "build_deliverables.py").read_text(encoding="utf-8")
        td = (ROOT / "scripts" / "dev" / "build_technical_dossier.py").read_text(encoding="utf-8")
        self.assertNotIn('RELEASE_TAG = "v1.2.1"', bd)
        self.assertNotIn("EA_Technical_Dossier_v1.2.3.docx", td)


if __name__ == "__main__":
    unittest.main()
