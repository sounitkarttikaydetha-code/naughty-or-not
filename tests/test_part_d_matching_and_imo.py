"""Tests for Part D: Nayara matching fixes (D1) and IMO validation (D2)."""

import json
import sqlite3
import pytest
from streamlit.testing.v1 import AppTest

from modules.engine.engine import PythonEngine
from modules.raw_search.engine import RawSearchEngine
from modules.screening.identifiers import (
    IMO_INVALID_MSG,
    IMO_LOG_NOTE,
    validate_and_normalize_imo,
    validate_imo,
)
from modules.screening.tiering import (
    TIER_POSSIBLE_MATCH,
    TIER_POTENTIAL_MATCH,
    screen_query_all_lists,
)


@pytest.fixture(scope="module")
def py_engine():
    return PythonEngine()


def test_d1_nayra_energy_typo_finds_nayara_uk_and_eu(py_engine):
    """D1: 'Nayra Energy' (one-letter typo) -> Nayara on UK and EU at POSSIBLE or better."""
    res = screen_query_all_lists("Nayra Energy", client=py_engine, query_type="organisation")
    for lst in ("uk_csl", "eu_csl"):
        best = res[lst]["best_hit"]
        assert best["tier"] in (TIER_POSSIBLE_MATCH, TIER_POTENTIAL_MATCH), f"{lst}: {best}"
        assert "nayara" in best["primary_name"].lower()


def test_d1_acme_energy_limited_no_possible_on_generic_only(py_engine):
    """D1: 'Acme Energy Limited' -> no POSSIBLE/LIKELY on Gulf Energy Limited or any generic-only overlap."""
    res = screen_query_all_lists("Acme Energy Limited", client=py_engine, query_type="organisation")
    for lst, data in res.items():
        assert not data["red_hits"], f"{lst} had unexpected RED: {data['red_hits']}"
        assert not data["orange_hits"], f"{lst} had unexpected ORANGE: {data['orange_hits']}"


def test_d1_nayara_plus_cin_is_likely_id_match(py_engine):
    """D1: 'Nayara' plus CIN U11100GJ1989PLC032116 -> LIKELY with id_match on EU."""
    res = screen_query_all_lists(
        "Nayara",
        client=py_engine,
        query_type="organisation",
        identifiers=["U11100GJ1989PLC032116"],
    )
    eu_best = res["eu_csl"]["best_hit"]
    assert eu_best["tier"] == TIER_POTENTIAL_MATCH
    assert eu_best["reason"] == "id_match"


def test_d1_nayara_energy_limited_uk_eu_likely_ofac_un_clear(py_engine):
    """D1: 'Nayara Energy Limited' -> LIKELY on UK and EU, nothing (>= POSSIBLE) on OFAC or UN."""
    res = screen_query_all_lists("Nayara Energy Limited", client=py_engine, query_type="organisation")
    assert res["uk_csl"]["best_hit"]["tier"] == TIER_POTENTIAL_MATCH
    assert res["eu_csl"]["best_hit"]["tier"] == TIER_POTENTIAL_MATCH
    assert res["us_ofac"]["best_hit"]["tier"] not in (TIER_POSSIBLE_MATCH, TIER_POTENTIAL_MATCH)
    assert res["un_csl"]["best_hit"]["tier"] not in (TIER_POSSIBLE_MATCH, TIER_POTENTIAL_MATCH)


def test_d2_valid_imo_accepted_and_normalized():
    """D2: Valid IMO accepted and normalized to 7 digits (with/without prefix, spaces, case)."""
    for raw in ("9239458", "IMO 9239458", "IMO9239458", "imo  923 9458"):
        ok, norm, err = validate_and_normalize_imo(raw)
        assert ok is True, f"Failed for {raw!r}: {err}"
        assert norm == "9239458"
        assert err is None


def test_d2_invalid_imo_check_digit_and_length_rejected():
    """D2: Wrong check digit and 6/8-digit IMOs are rejected with the exact user message."""
    for bad in ("9239451", "IMO 9239451", "923945", "92394580"):
        ok, norm, err = validate_and_normalize_imo(bad)
        assert ok is False
        assert norm is None
        assert err == IMO_INVALID_MSG


def test_d2_raw_search_ids_only_rejects_invalid_imo():
    """D2: Text search 'IDs and numbers only' rejects invalid IMO and logs 'IMO not valid: not used'."""
    raw_eng = RawSearchEngine()
    res = raw_eng.search("IMO 9239451", search_field="IDs and numbers only")
    assert res["status"] == "INVALID_QUERY"
    assert res["message"] == IMO_INVALID_MSG
    assert res["log_note"] == IMO_LOG_NOTE


def test_d2_vessel_name_plus_invalid_imo_screens_name_and_logs(tmp_path, monkeypatch):
    """D2: Vessel name + invalid IMO screens name only, shows message, and logs 'IMO not valid: not used'."""
    db_file = tmp_path / "screening.db"
    monkeypatch.setenv("NAUGHTY_LOGS_DIR", str(tmp_path))
    monkeypatch.setenv("NAUGHTY_REPORTS_DIR", str(tmp_path))

    from pathlib import Path
    app_path = str(Path(__file__).resolve().parent.parent / "app" / "app.py")
    at = AppTest.from_file(app_path, default_timeout=30)
    at.session_state["acknowledged"] = True
    at.run(timeout=15)

    # Select Vessel search type
    sb = [s for s in at.selectbox if "Search Type" in s.label][0]
    sb.select("Vessel").run(timeout=15)

    for ti in at.text_input:
        if "Vessel Name" in ti.label:
            ti.input("SIBERIA")
        elif "IMO Number" in ti.label:
            ti.input("IMO 9239451")

    for btn in at.button:
        if "Screen Entity" in btn.label:
            btn.click()
            break
    at.run(timeout=30)

    assert not at.exception
    warnings = [w.value for w in at.warning]
    assert any(IMO_INVALID_MSG in w for w in warnings), f"Expected IMO warning in {warnings}"

    # Verify log recorded "IMO not valid: not used"
    from modules.reporting.logger import DB_PATH
    # Check either tmp_path/screening.db or DB_PATH
    target_db = db_file if db_file.is_file() else DB_PATH
    if target_db.is_file():
        conn = sqlite3.connect(str(target_db))
        rows = conn.execute("SELECT inputs FROM screening_logs ORDER BY id DESC LIMIT 1").fetchall()
        conn.close()
        assert rows and IMO_LOG_NOTE in rows[0][0]


def test_d2_mutation_skipping_validation_fails():
    """D2 mutation: Skipping IMO check-digit validation must fail."""
    ok, _ = validate_imo("9239451")
    assert ok is False, "Mutation that skips IMO validation would allow check-digit mismatch 9239451"


def test_d2_ownership_import_validates_and_normalizes_imo():
    """D2: Ownership import normalizes valid IMO to 7 digits and rejects invalid IMO with 'IMO not valid: not used'."""
    from modules.ownership.importer import parse_ownership_table

    csv_data = (
        "Owner Name,Ownership %,IMO Number\n"
        "Valid Vessel Co,50,IMO 9239458\n"
        "Bad Vessel Co,25,IMO 9239451\n"
    ).encode("utf-8")
    nodes, warnings = parse_ownership_table(csv_data, filename="test.csv")
    assert len(nodes) == 2
    assert nodes[0].id_number == "9239458"
    assert nodes[1].id_number == ""
    assert IMO_LOG_NOTE in nodes[1].notes
    assert any(IMO_INVALID_MSG in w and IMO_LOG_NOTE in w for w in warnings)
