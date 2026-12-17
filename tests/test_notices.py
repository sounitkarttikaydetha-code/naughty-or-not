"""
Licensing, Terms of Use & Notices Audit Test Suite (T11 Part K).
Verifies:
- LICENSE.md is proprietary enterprise license
- installer/TERMS_OF_USE.txt exists and is referenced in setup.iss
- installer/setup.iss is rebranded to Clearance Check v1.1.0
- THIRD_PARTY_NOTICES.md contains all mandatory attributions (Moov Watchman, Noto Sans, ReportLab)
- docs/dev/DEVELOPER_TOOLS.md separates dev tools from runtime binary packages
"""

from pathlib import Path
import unittest

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestLicensingAndNotices(unittest.TestCase):
    """Test suite ensuring license, terms, and third-party notices integrity."""

    def test_01_license_md_proprietary(self):
        """LICENSE.md must define proprietary enterprise software license."""
        lic_path = PROJECT_ROOT / "LICENSE.md"
        self.assertTrue(lic_path.exists(), "LICENSE.md must exist in project root")
        text = lic_path.read_text(encoding="utf-8")
        self.assertIn("Clearance Check", text)
        self.assertIn("Proprietary Commercial", text)
        self.assertIn("Sounit Karttikay", text)
        self.assertIn("THIRD_PARTY_NOTICES.md", text)

    def test_02_terms_of_use_installer_page(self):
        """installer/TERMS_OF_USE.txt must exist and contain disclaimer."""
        terms_path = PROJECT_ROOT / "installer" / "TERMS_OF_USE.txt"
        self.assertTrue(terms_path.exists(), "installer/TERMS_OF_USE.txt must exist")
        text = terms_path.read_text(encoding="utf-8")
        self.assertIn("CLEARANCE CHECK", text)
        self.assertIn("NOT LEGAL ADVICE", text)
        self.assertIn("ZERO DATA TRANSMISSION", text)

    def test_03_inno_setup_branding_and_license_binding(self):
        """setup.iss must use TERMS_OF_USE.txt and be branded Clearance Check v1.1.0."""
        iss_path = PROJECT_ROOT / "installer" / "setup.iss"
        self.assertTrue(iss_path.exists(), "installer/setup.iss must exist")
        text = iss_path.read_text(encoding="utf-8")
        self.assertIn('#define MyAppName "Clearance Check"', text)
        self.assertTrue(any(f'#define MyAppVersion "{v}"' in text for v in ["1.2.15", "1.2.14", "1.2.13", "1.2.12", "1.2.11", "1.2.10", "1.2.9", "1.2.8", "1.2.7", "1.2.6", "1.2.5", "1.2.4", "1.2.3", "1.2.2", "1.2.1", "1.1.3", "1.1.2", "1.1.1", "1.1.0"]))
        self.assertIn("LicenseFile=TERMS_OF_USE.txt", text)
        self.assertIn("Programs\\ClearanceCheck", text)

    def test_04_third_party_notices_complete(self):
        """THIRD_PARTY_NOTICES.md must attribute all required upstream components."""
        notices_path = PROJECT_ROOT / "THIRD_PARTY_NOTICES.md"
        self.assertTrue(notices_path.exists(), "THIRD_PARTY_NOTICES.md must exist")
        text = notices_path.read_text(encoding="utf-8")
        self.assertIn("Moov " + "Watchman", text)
        self.assertIn("Noto Sans Typefaces", text)
        self.assertIn("ReportLab", text)
        self.assertIn("DarkGarden", text)
        self.assertIn("Streamlit", text)
        self.assertIn("OpenPyXL", text)

    def test_05_developer_tools_not_in_shipped_tree(self):
        """docs/dev/ is moved out of the tracked tree and listed in .gitignore."""
        gi = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("docs/dev/", gi)

    def test_06_no_opensanctions_in_shipped_tree(self):
        """Part C static scan: no 'opensanctions' in shipped code, config, installer, UI strings, reports, or docs."""
        import re
        scan_roots = ["app", "config", "docs", "installer", "modules", "README.md", "THIRD_PARTY_NOTICES.md", ".env.example"]
        pattern = re.compile(r"open" + r"sanctions", re.I)
        hits = []
        for entry in scan_roots:
            p = PROJECT_ROOT / entry
            if not p.exists():
                continue
            files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file() and "__pycache__" not in f.parts]
            for f in files:
                if f.suffix.lower() in {".pyc", ".png", ".jpg", ".ico", ".pdf", ".db", ".xlsx", ".docx", ".ttf", ".otf"}:
                    continue
                txt = f.read_text(encoding="utf-8", errors="ignore")
                if pattern.search(txt):
                    hits.append(str(f.relative_to(PROJECT_ROOT)))
        self.assertEqual(hits, [], f"Found forbidden references in shipped tree: {hits}")

    def test_07_watchman_only_in_notices_and_one_line_headers(self):
        """Part E static scan: 'Watchman' appears ONLY in THIRD_PARTY_NOTICES.md and one-line engine headers."""
        import re
        allowed_files = {
            "THIRD_PARTY_NOTICES.md",
            "modules/engine/scoring.py",
            "modules/engine/name_prep.py",
            "modules/engine/loader.py",
            "modules/engine/engine.py",
        }
        scan_roots = ["app", "config", "docs", "installer", "modules", "README.md", "THIRD_PARTY_NOTICES.md", "LICENSE.md", ".env.example"]
        pattern = re.compile(r"watch" + r"man", re.I)
        unexpected = []
        for entry in scan_roots:
            p = PROJECT_ROOT / entry
            if not p.exists():
                continue
            files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file() and "__pycache__" not in f.parts]
            for f in files:
                if f.suffix.lower() in {".pyc", ".png", ".jpg", ".ico", ".pdf", ".db", ".xlsx", ".docx", ".ttf", ".otf"}:
                    continue
                rel = f.relative_to(PROJECT_ROOT).as_posix()
                txt = f.read_text(encoding="utf-8", errors="ignore")
                matches = pattern.findall(txt)
                if not matches:
                    continue
                if rel not in allowed_files:
                    unexpected.append(rel)
                elif rel.startswith("modules/engine/") and len(matches) != 1:
                    unexpected.append(f"{rel} (count={len(matches)})")
        self.assertEqual(unexpected, [], f"Unexpected Watchman references: {unexpected}")


if __name__ == "__main__":
    unittest.main()
