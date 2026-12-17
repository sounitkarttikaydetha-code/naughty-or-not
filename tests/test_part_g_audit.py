"""Static audit guard tests for Watchman/moov attribution, security patterns, and dead-code removal."""

from __future__ import annotations

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent.parent


class TestPartGAudit(unittest.TestCase):
    def test_01_no_watchman_or_moov_outside_allowed_places(self):
        allowed_watchman = {
            "THIRD_PARTY_NOTICES.md",
            "modules/engine/scoring.py",
            "modules/engine/name_prep.py",
            "modules/engine/loader.py",
            "modules/engine/engine.py",
        }
        rx = re.compile(r"watchman|moov", re.I)
        hits = []
        for folder in ("app", "modules", "config", "installer", "docs", "scripts"):
            for p in (ROOT / folder).rglob("*"):
                if not p.is_file() or "dev" in p.parts:
                    continue
                if p.suffix not in (".py", ".yaml", ".yml", ".iss", ".txt", ".bat", ".spec", ".md"):
                    continue
                rel = p.relative_to(ROOT).as_posix()
                for idx, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                    if rx.search(line):
                        if rel in allowed_watchman and idx <= 5:
                            continue
                        hits.append(f"{rel}:{idx}")
        self.assertEqual(hits, [], f"Unexpected Watchman/moov references: {hits}")

    def test_02_no_shell_true_or_verify_false_in_shipped_code_or_tests(self):
        rx = re.compile(r"shell\s*=\s*True|verify\s*=\s*False")
        hits = []
        for folder in ("app", "modules", "scripts", "tests"):
            for p in (ROOT / folder).rglob("*.py"):
                if "dev" in p.parts or p.name == "test_part_g_audit.py":
                    continue
                for idx, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                    if rx.search(line):
                        hits.append(f"{p.relative_to(ROOT).as_posix()}:{idx}")
        self.assertEqual(hits, [], f"Unsafe shell=True / verify=False found: {hits}")

    def test_03_no_os_bulk_in_shipped_scripts(self):
        txt = (ROOT / "scripts" / "source_update_check.py").read_text(encoding="utf-8")
        self.assertNotIn("os_bulk", txt)


if __name__ == "__main__":
    unittest.main()
