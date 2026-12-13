"""Tests for T21 Part 3: EU high-risk third countries (AML) & BIS Denied Persons List via US CSL."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import json

from modules.engine.engine import PythonEngine
from modules.screening.country import CountryEngine
from modules.screening.tiering import TIER_POTENTIAL_MATCH, screen_query_all_lists


def test_eu_high_risk_listed_and_clean_countries():
    ce = CountryEngine()
    res_alg = ce.screen_country("Algeria")
    assert res_alg["eu_high_risk"] is True
    assert "EU high-risk third country (AML): Yes — per Commission Delegated Regulation (EU) 2016/1675" in res_alg["eu_high_risk_line"]
    assert res_alg["eu_high_risk_stale"] is False

    res_in = ce.screen_country("India")
    assert res_in["eu_high_risk"] is False
    assert "EU high-risk third country (AML): No — per Commission Delegated Regulation (EU) 2016/1675" in res_in["eu_high_risk_line"]


def test_eu_high_risk_stale_over_60_days():
    ce = CountryEngine()
    future_dt = datetime.now(timezone.utc) + timedelta(days=90)
    res = ce.check_eu_high_risk("Algeria", current_date=future_dt)
    assert res["eu_high_risk_stale"] is True
    assert res["eu_high_risk_status"] == "EU high-risk list: update due"


def test_bis_denial_order_covered_via_us_csl_denied_persons_list():
    import csv
    from modules.common.source_manager import get_source_file_path
    eng = PythonEngine()
    res = screen_query_all_lists("Aeroflot", client=eng, query_type="airline")
    red_ids = {h["source_id"] for h in (res["us_csl"].get("red_hits") or [])}
    assert red_ids, "Expected at least one red hit for Aeroflot in us_csl"

    dpl_sources = []
    with open(get_source_file_path("us_csl"), encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if row.get("_id") in red_ids or row.get("entity_number") in red_ids:
                dpl_sources.append((row.get("_id"), row.get("source", "")))
    assert any("Denied Persons List" in src for _, src in dpl_sources), f"Expected Denied Persons List in {dpl_sources}"
