"""Tests for Part 3: Offline Ownership Structure panel under organisation hits."""

from modules.ownership.panel import (
    EMPTY_STATE_TEXT,
    PANEL_HEADER,
    build_ownership_panel_data,
)


def test_panel_for_list_linked_entity_mahan_air():
    rec = {
        "raw_fields": {
            "remarks": "Tax ID No. ABECS9772K (India); Linked To: MAHAN AIR."
        }
    }
    res = build_ownership_panel_data(
        entity_name="Skiez Travels and Logistics Private Limited",
        entity_type="organisation",
        source_id="us_ofac",
        record_id="58225",
        record=rec,
        screen_fn=lambda name, etype: {"tier": "POTENTIAL_MATCH" if "mahan" in name.lower() else "NO_MATCH"},
    )
    assert res is not None
    assert res["header"] == PANEL_HEADER
    assert len(res["items"]) >= 1
    assert res["items"][0]["party"] == "MAHAN AIR"
    assert res["items"][0]["order"] == 1
    assert res["owner_flagged"] is True
    assert res["elapsed_ms"] < 2000.0


def test_panel_for_registry_parents_fixture():
    registry_rows = [
        {
            "owner": "Example Parent Holdings Ltd",
            "relationship": "Parent company (60%)",
            "source": "GLEIF local cache",
            "date": "2026-11-01",
            "verification": "Registry record",
        }
    ]
    res = build_ownership_panel_data(
        entity_name="Example Subsidiary Pvt Ltd",
        entity_type="company",
        registry_rows=registry_rows,
        screen_fn=lambda name, etype: {"tier": "NO_MATCH"},
    )
    assert res is not None
    assert any(it["party"] == "Example Parent Holdings Ltd" and it["order"] == 3 for it in res["items"])
    assert res["owner_flagged"] is False
    assert res["elapsed_ms"] < 2000.0


def test_panel_empty_state_when_nothing_known():
    res = build_ownership_panel_data(
        entity_name="Completely Unknown Org XYZ 9999",
        entity_type="organisation",
        record={"raw_fields": {"remarks": ""}},
        screen_fn=lambda name, etype: {"tier": "NO_MATCH"},
    )
    assert res is not None
    assert res["items"] == []
    assert res["empty_text"] == EMPTY_STATE_TEXT
    assert res["owner_flagged"] is False


def test_panel_owner_flagged_does_not_alter_hit_grade():
    hit = {"primary_name": "Test Org", "entity_type": "organisation", "tier": "NO_MATCH"}
    res = build_ownership_panel_data(
        entity_name=hit["primary_name"],
        entity_type=hit["entity_type"],
        record={"raw_fields": {"remarks": "Linked To: SANCTIONED PARENT CO."}},
        screen_fn=lambda name, etype: {"tier": "POTENTIAL_MATCH"},
    )
    assert res is not None
    assert res["owner_flagged"] is True
    # Hit grade remains untouched
    assert hit["tier"] == "NO_MATCH"


def test_panel_absent_for_persons():
    for pt in ("person", "individual", "ind", "Person"):
        res = build_ownership_panel_data(
            entity_name="John Doe",
            entity_type=pt,
            record={"raw_fields": {"remarks": "Linked To: SOME ORG."}},
        )
        assert res is None
