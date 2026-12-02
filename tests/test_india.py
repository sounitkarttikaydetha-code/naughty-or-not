"""Unit tests for modules.india.client and modules.india.parser."""

import pytest
from pathlib import Path
from modules.india.client import IndiaClient
from modules.india.parser import (
    parse_first_schedule,
    parse_fourth_schedule,
    parse_unlawful_associations,
)


@pytest.fixture(scope="module")
def india_client():
    return IndiaClient()


def test_the_resistance_front_with_parent(india_client):
    """'The Resistance Front' must return 🔴 POTENTIAL_MATCH with parent Lashkar-E-Taiba."""
    res = india_client.screen("The Resistance Front")
    assert res["tier_icon"] == "🔴"
    assert res["tier"] == "POTENTIAL_MATCH"
    assert res["top_match"] is not None
    assert res["parent_organization"] == "Lashkar-E-Taiba"
    assert "First Schedule" in res["schedule"]


def test_hafiz_saeed_individual(india_client):
    """'Hafiz Saeed' must return 🔴 POTENTIAL_MATCH with MHA official serial number #2."""
    res = india_client.screen("Hafiz Saeed")
    assert res["tier_icon"] == "🔴"
    assert res["tier"] == "POTENTIAL_MATCH"
    assert res["top_match"] is not None
    assert res["top_match"]["authority_id"] == "2"
    assert "Fourth Schedule" in res["schedule"]
    assert any("Hafiz Saeed" in (m["matched_name"] or "") for m in res["matches"])


def test_mha_fourth_schedule_ids(india_client):
    """Verify official MHA serial numbers for 3 other key individuals:
    - Masood Azhar: #1
    - Dawood Ibrahim: #4
    - Mohammed Shaheed Faisal: #80
    """
    res_azhar = india_client.screen("Masood Azhar")
    assert res_azhar["top_match"]["authority_id"] == "1"

    res_dawood = india_client.screen("Dawood Ibrahim")
    assert res_dawood["top_match"]["authority_id"] == "4"

    res_faisal = india_client.screen("Mohammed Shaheed Faisal")
    assert res_faisal["top_match"]["authority_id"] == "80"


def test_revolutionary_peoples_front_with_parent(india_client):
    """'Revolutionary People's Front' must return 🔴 POTENTIAL_MATCH with parent 'Meitei Extremist Organizations'."""
    res = india_client.screen("Revolutionary People's Front")
    assert res["tier_icon"] == "🔴"
    assert res["tier"] == "POTENTIAL_MATCH"
    assert res["top_match"] is not None
    assert res["parent_organization"] == "Meitei Extremist Organizations"
    assert "Unlawful Associations" in res["schedule"]


def test_campus_front_of_india(india_client):
    """'Campus Front of India' must return 🔴 POTENTIAL_MATCH with parent 'Popular Front of India'."""
    res = india_client.screen("Campus Front of India")
    assert res["tier_icon"] == "🔴"
    assert res["tier"] == "POTENTIAL_MATCH"
    assert res["top_match"] is not None
    assert res["parent_organization"] == "Popular Front of India"
    assert "Unlawful Associations" in res["schedule"]


def test_shahzad_bhatti_network(india_client):
    """'Shahzad Bhatti Network' (#46 in First Schedule) must return 🔴 POTENTIAL_MATCH."""
    res = india_client.screen("Shahzad Bhatti Network")
    assert res["tier_icon"] == "🔴"
    assert res["tier"] == "POTENTIAL_MATCH"
    assert res["top_match"] is not None
    assert res["top_match"]["authority_id"] == "46"
    assert "First Schedule" in res["schedule"]


def test_clean_entities_no_match(india_client):
    """Clean commercial entities like 'Jaipur International Airport Limited' and 'Air India' must return ✅ NO_MATCH."""
    res_airport = india_client.screen("Jaipur International Airport Limited")
    assert res_airport["tier_icon"] == "✅"
    assert res_airport["tier"] == "NO_MATCH"
    assert len(res_airport["matches"]) == 0

    res_airline = india_client.screen("Air India")
    assert res_airline["tier_icon"] == "✅"
    assert res_airline["tier"] == "NO_MATCH"
    assert len(res_airline["matches"]) == 0


def test_visibility_of_parse_failure():
    """If a source fails or file is corrupt, client must return ⚪ NOT_CHECKED with last_good_date."""
    non_existent = Path("data/india/does_not_exist.pdf")
    res_fs = parse_first_schedule(non_existent)
    assert res_fs["status"] == "FAILED"
    assert "File not found" in res_fs["error"]
    assert res_fs["last_good_date"] == "2026-10-01"

    client = IndiaClient(first_schedule_path=non_existent)
    res_screen = client.screen("Hafiz Saeed")
    assert res_screen["tier_icon"] == "⚪"
    assert res_screen["tier"] == "NOT_CHECKED"
    assert res_screen["finding"] == "SOURCE_UNAVAILABLE"
    assert res_screen["last_good_date"] == "2026-10-01"


def test_reconciliation_entity_counts():
    """Verify entity counts against OpenSanctions baseline (80 individuals, 46 base first schedule)."""
    fs = parse_first_schedule()
    assert fs["status"] == "OK"
    assert len(fs["entities"]) >= 46

    ind = parse_fourth_schedule()
    assert ind["status"] == "OK"
    assert len(ind["entities"]) == 80  # Exactly 80 individuals from MHA Fourth Schedule

    unl = parse_unlawful_associations()
    assert unl["status"] == "OK"
    assert len(unl["entities"]) >= 23  # 23 base rows expanded with sub-groups and fronts


def test_raw_index_india_counts():
    """Verify that raw indexer parses all 44 Section 3 unlawful associations (Finding A-13)."""
    from modules.raw_search.indexer import parse_india_records
    records = parse_india_records()
    ua_records = [r for r in records if r[0] == "in_mha_unlawful_assoc"]
    fs_records = [r for r in records if r[0] == "in_mha_first_schedule"]
    ind_records = [r for r in records if r[0] == "in_mha_fourth_schedule"]
    assert len(ua_records) == 44, f"Expected 44 unlawful associations in raw index, got {len(ua_records)}"
    assert len(fs_records) == 48, f"Expected 48 First Schedule organisations in raw index, got {len(fs_records)}"
    assert len(ind_records) == 80, f"Expected 80 Fourth Schedule individuals in raw index, got {len(ind_records)}"


def test_b1_mha_queries_and_benchmark_integration():
    """Verify B1: all 4 MHA queries hit their MHA list via IndiaClient and run_query_set merge."""
    from scripts.run_query_set import _merge_india_results, _summarize_list_results

    client = IndiaClient()
    cases = [
        ("Students Islamic Movement of India", "ORGANIZATION", "in_mha_first_schedule", "IN-UAPA-ORG-22"),
        ("Popular Front of India", "ORGANIZATION", "in_mha_unlawful_assoc", "IN-UAPA-ASSOC-13-PFI"),
        ("Campus Front of India", "ORGANIZATION", "in_mha_unlawful_assoc", "IN-UAPA-ASSOC-13-Campus_Front_of_India"),
        ("Hafiz Saeed", "INDIVIDUAL", "in_mha_fourth_schedule", "IN-UAPA-IND-2"),
    ]
    seen_sources = set()
    for query, stype, expected_src, expected_id in cases:
        res = client.screen(query, search_type=stype)
        assert res["tier"] == "POTENTIAL_MATCH", f"{query} returned {res['tier']}"
        list_res = {}
        _merge_india_results(list_res, res, query=query, query_type="person" if stype == "INDIVIDUAL" else "organisation")
        assert expected_src in list_res, f"{query} missing {expected_src} in {list(list_res.keys())}"
        overall_tier, top_src, top_id, _, _, _, _, _, all_ids = _summarize_list_results(list_res)
        assert overall_tier in {"LIKELY", "POSSIBLE"}
        assert top_src == expected_src
        assert expected_id in all_ids
        seen_sources.add(top_src)
    assert seen_sources == {"in_mha_first_schedule", "in_mha_fourth_schedule", "in_mha_unlawful_assoc"}


def test_t20_item1_salman_sheikh_not_likely_and_mutation_guard(monkeypatch):
    """T20 Item 1: Salman Sheikh is capped below LIKELY via tiering.py; bypassing tiering fails."""
    from modules.screening import tiering
    from scripts.run_query_set import _merge_india_results, _summarize_list_results

    client = IndiaClient()
    raw_res = client.screen("Salman Sheikh", search_type="INDIVIDUAL")
    assert raw_res["tier"] == "POTENTIAL_MATCH"  # Raw IndiaClient still returns POTENTIAL_MATCH

    tiered = tiering.tier_india_results("Salman Sheikh", raw_res, query_type="person")
    assert tiered["tier"] != tiering.TIER_POTENTIAL_MATCH
    assert tiered["tier"] == tiering.TIER_POSSIBLE_MATCH

    list_res = {}
    _merge_india_results(list_res, raw_res, query="Salman Sheikh", query_type="person")
    overall_tier, _, _, _, _, _, _, _, _ = _summarize_list_results(list_res)
    assert overall_tier != "LIKELY"

    # Mutation check: if tier_single_entity were bypassed (returning raw POTENTIAL_MATCH),
    # Salman Sheikh would wrongly become LIKELY
    def _bypass_tier(query, entity, **kwargs):
        return {
            "tier": tiering.TIER_POTENTIAL_MATCH,
            "reason": "bypassed",
            "score": entity.get("match", 0.0),
            "primary_name": entity.get("name", ""),
            "matched_name": entity.get("name", ""),
            "source_list": entity.get("sourceList", ""),
            "source_id": entity.get("sourceID", ""),
            "program": "",
        }

    monkeypatch.setattr(tiering, "tier_single_entity", _bypass_tier)
    mutated = tiering.tier_india_results("Salman Sheikh", raw_res, query_type="person")
    assert mutated["tier"] == tiering.TIER_POTENTIAL_MATCH, "Mutation check must detect bypassed tiering"



