"""Verification tests for v1.2.17-rc3 security audit fixes (Bandit B324 & B608)."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from modules.ftm.store import StatementStore, deterministic_entity_id

ROOT = Path(__file__).resolve().parents[1]


def test_deterministic_entity_id_stable():
    eid = deterministic_entity_id("us_ofac", "12927")
    assert eid.startswith("cc-us_ofac-")
    assert len(eid) == len("cc-us_ofac-") + 24


def test_ftm_store_parameterized_query_handles_sql_injection():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        store = StatementStore(db_path=Path(td) / "ftm.db")
        rows = store.get_statements(entity_id="' OR '1'='1")
        assert rows == []


def test_bandit_has_no_high_or_medium_in_ftm():
    res = subprocess.run(
        [sys.executable, "-m", "bandit", "-r", "modules/ftm", "-f", "json", "-q"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    data = json.loads(res.stdout or "{}")
    bad = [
        r for r in data.get("results", [])
        if r.get("issue_severity") in ("HIGH", "MEDIUM")
    ]
    assert not bad, f"Unexpected HIGH/MEDIUM Bandit findings: {bad}"
