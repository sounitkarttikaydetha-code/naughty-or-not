"""Tests for Part 1: Real-life ownership examples, trust ranges, what-if threshold, and hit pre-fill."""

from pathlib import Path

from modules.ownership.engine import UBOEngine
from modules.ownership.examples import (
    EXAMPLE_STRUCTURES,
    build_mahan_air_example,
    build_prefill_from_hit,
    build_sheremetyevo_example,
    compute_trust_range_flags,
    extract_ofac_identifiers,
)
from modules.ownership.models import Counterparty

ROOT = Path(__file__).resolve().parents[1]


def test_example_selector_has_both_examples():
    assert set(EXAMPLE_STRUCTURES.keys()) == {"sheremetyevo", "mahan_air"}
    assert "Sheremetyevo" in EXAMPLE_STRUCTURES["sheremetyevo"]["title"]
    assert "Mahan Air" in EXAMPLE_STRUCTURES["mahan_air"]["title"]


def test_alpha_ground_services_removed_from_shipped_ui():
    ui_txt = (ROOT / "modules" / "ownership" / "ui.py").read_text(encoding="utf-8")
    assert "Alpha Ground Services" not in ui_txt
    assert "Load Example: Alpha" not in ui_txt


def test_sheremetyevo_arithmetic_and_disclaimer():
    ex = build_sheremetyevo_example(include_domodedovo=False)
    assert "Illustrative structure from public information" in ex["label"]
    assert "Not a legal conclusion" in ex["label"]
    checks = ex["arithmetic_checks"]
    assert abs(checks["rotenberg_effective_pct"] - 22.98) < 0.01
    assert abs(checks["trust_effective_pct"] - 43.0843) < 0.01
    assert abs(checks["aeroflot_direct_pct"] - 2.43) < 0.01
    assert abs(checks["state_direct_pct"] - 30.46) < 0.01
    assert abs(checks["management_direct_pct"] - 1.05) < 0.01

    engine = UBOEngine()
    res = engine.evaluate_structure(
        counterparty=ex["counterparty"],
        holdings=ex["holdings"],
        control_relations=ex["control_relations"],
        key_persons=ex["key_persons"],
        auto_screen=False,
    )
    assert abs(res.effective_holdings["Arkady Rotenberg"] - 22.9757) < 0.05
    assert abs(res.effective_holdings["Family Trust (Ponomarenko & Skorobogatko)"] - 43.0843) < 0.05
    assert abs(res.effective_holdings["PJSC Aeroflot"] - 2.43) < 0.01


def test_sheremetyevo_trust_range_flags():
    ex = build_sheremetyevo_example()
    td = ex["trust_disclosure"]
    assert td["split_status"] == "Beneficiary split not disclosed"
    fake_results = {
        "Alexander Ponomarenko": {
            "us_ofac": {"tier": "POSSIBLE_MATCH_REVIEW"},
            "eu_csl": {"tier": "POSSIBLE_MATCH_REVIEW"},
            "uk_csl": {"tier": "POTENTIAL_MATCH"},
        },
        "Alexander Skorobogatko": {
            "us_ofac": {"tier": "NO_MATCH"},
            "eu_csl": {"tier": "NO_MATCH"},
            "uk_csl": {"tier": "NO_MATCH"},
        },
    }
    rows = compute_trust_range_flags(td, fake_results)
    by_name = {r["beneficiary"]: r for r in rows}
    assert by_name["Alexander Ponomarenko"]["range_in_parent"] == "0% to 65.22%"
    assert by_name["Alexander Ponomarenko"]["range_effective"] == "0% to 43.08%"
    assert "Cannot be ruled out" in by_name["Alexander Ponomarenko"]["flags"]["US"]
    assert "Cannot be ruled out" in by_name["Alexander Ponomarenko"]["flags"]["EU"]
    assert "Cannot be ruled out" in by_name["Alexander Ponomarenko"]["flags"]["UK"]
    assert "No match found" in by_name["Alexander Skorobogatko"]["flags"]["US"]


def test_sheremetyevo_optional_domodedovo():
    ex_no = build_sheremetyevo_example(include_domodedovo=False)
    ex_yes = build_sheremetyevo_example(include_domodedovo=True)
    assert len(ex_no["linked_edges"]) == 0
    assert len(ex_yes["linked_edges"]) == 1
    assert "Domodedovo" in ex_yes["linked_edges"][0]["to"]


def test_mahan_air_linked_edges_are_not_ownership():
    ex = build_mahan_air_example(tang_xin_pct=50.0)
    assert "Illustrative structure from public information" in ex["label"]
    linked_names = {e["from"] for e in ex["linked_edges"]}
    assert "Shanghai Wings International Logistics Co" in linked_names
    assert "Skiez Travels and Logistics Private Limited" in linked_names
    assert "Air Cargo Pro Limited" in linked_names
    for e in ex["linked_edges"]:
        assert e["edge_type"] == "linked"
    holding_names = {h.shareholder_name for h in ex["holdings"]}
    assert "Mol-Al-Movahedin Charity Institute" in holding_names
    assert "Skiez Travels and Logistics Private Limited" not in holding_names


def test_mahan_air_what_if_50_vs_49_9():
    engine = UBOEngine()

    ex_50 = build_mahan_air_example(tang_xin_pct=50.0)
    h_50 = [h for h in ex_50["holdings"] if h.entity_name == "Shanghai Elite International Travel Co"]
    h_50[0].is_blocked = True
    h_50[0].blocked_source = "us_ofac"
    h_50[0].user_override = "Confirmed match"
    res_50 = engine.evaluate_structure(
        counterparty=Counterparty(name="Shanghai Elite International Travel Co", jurisdiction="China"),
        holdings=h_50,
        auto_screen=False,
    )
    assert res_50.ofac_blocked is True
    assert abs(res_50.ofac_aggregate_pct - 50.0) < 0.01

    ex_499 = build_mahan_air_example(tang_xin_pct=49.9)
    h_499 = [h for h in ex_499["holdings"] if h.entity_name == "Shanghai Elite International Travel Co"]
    h_499[0].is_blocked = True
    h_499[0].blocked_source = "us_ofac"
    h_499[0].user_override = "Confirmed match"
    res_499 = engine.evaluate_structure(
        counterparty=Counterparty(name="Shanghai Elite International Travel Co", jurisdiction="China"),
        holdings=h_499,
        auto_screen=False,
    )
    assert res_499.ofac_blocked is False
    assert abs(res_499.ofac_aggregate_pct - 49.9) < 0.01


def test_prefill_from_hit_and_ofac_identifiers():
    fake_rec = {
        "raw_fields": {
            "remarks": (
                "Tax ID No. ABECS9772K (India); "
                "Identification Number U60210JK2020PTC011906 (India); "
                "Linked To: MAHAN AIR."
            )
        }
    }
    ids = extract_ofac_identifiers(fake_rec)
    labels = {x["label"]: x["value"] for x in ids}
    assert "U60210JK2020PTC011906 (India)" in labels["CIN / Identification Number"]
    assert "ABECS9772K (India)" in labels["Tax ID"]

    prefill = build_prefill_from_hit(
        name="SKIEZ TRAVELS AND LOGISTICS PRIVATE LIMITED",
        source_id="us_ofac",
        record_id="58225",
        record=fake_rec,
        country="India",
    )
    assert prefill["counterparty"].name == "SKIEZ TRAVELS AND LOGISTICS PRIVATE LIMITED"
    assert len(prefill["linked_edges"]) == 1
    assert prefill["linked_edges"][0]["from"] == "MAHAN AIR"
    assert "unverified" in prefill["linked_edges"][0]["label"].lower()
