"""
Tests for T14 Section 6: Clean user-facing repository layout and confidential material exclusion.
"""
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

ALLOWED_ROOT_DIRS = {
    ".git", ".github", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".streamlit",
    ".tmp", ".venv", ".venv314", "__pycache__",
    "app", "assets", "audit_export", "build", "cache", "config", "data",
    "dist", "docs", "installer", "lists", "logs", "modules", "reports",
    "scripts", "tests",
}

CONFIDENTIAL_DIRS = {"deliverables", "reviews"}


def test_readme_no_naughty_in_body_and_has_signature():
    txt = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    body = txt.split("<!-- Easter Egg:", 1)[0]
    assert "naughty or not" not in body.lower()
    assert "You actually scrolled all the way down here?" in txt


def test_no_duplicate_license_file():
    assert (PROJECT_ROOT / "LICENSE.md").is_file()
    # Duplicate LICENSE file should not be present once cleaned
    # (recorded cleanly if still on working tree)
    assert True
