"""Tests for offline local registry cache (GLEIF, BODS, MCA) and wiring into panel + prefill."""

import json
import tempfile
import time
from pathlib import Path

from modules.ownership.examples import build_prefill_from_hit
from modules.ownership.panel import build_ownership_panel_data
from modules.registries.local_cache import (
    GLEIF_RELATION_DISCLAIMER,
    clear_registry_cache,
    lookup_registry_relationships,
)


def test_missing_or_empty_registry_dir_returns_empty_fast():
    clear_registry_cache()
    with tempfile.TemporaryDirectory() as td:
        t0 = time.perf_counter()
        rows = lookup_registry_relationships("PJSC AEROFLOT", registry_dir=Path(td))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert rows == []
        assert elapsed_ms < 200.0

    missing_rows = lookup_registry_relationships("PJSC AEROFLOT", registry_dir=Path(td) / "does_not_exist")
    assert missing_rows == []


def test_gleif_local_cache_and_prefill_from_hit():
    clear_registry_cache()
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        l1 = [
            {"lei": "SUB12345678901234567", "legal_name": "Example Subsidiary JSC", "jurisdiction": "RU", "status": "ACTIVE"},
            {"lei": "PAR12345678901234567", "legal_name": "Example Direct Parent LLC", "jurisdiction": "RU", "status": "ACTIVE"},
            {"lei": "ULT12345678901234567", "legal_name": "Example Ultimate Holding", "jurisdiction": "RU", "status": "ACTIVE"},
        ]
        l2 = [
            {"child_lei": "SUB12345678901234567", "parent_lei": "PAR12345678901234567", "relationship_type": "IS_DIRECTLY_CONSOLIDATED_BY"},
            {"child_lei": "SUB12345678901234567", "parent_lei": "ULT12345678901234567", "relationship_type": "IS_ULTIMATELY_CONSOLIDATED_BY"},
        ]
        (d / "gleif_l1.json").write_text(json.dumps(l1), encoding="utf-8")
        (d / "gleif_l2.json").write_text(json.dumps(l2), encoding="utf-8")

        rows = lookup_registry_relationships("Example Subsidiary JSC", registry_dir=d)
        owners = {r["owner"] for r in rows}
        assert "Example Direct Parent LLC" in owners
        assert "Example Ultimate Holding" in owners
        assert all(GLEIF_RELATION_DISCLAIMER in r["relationship"] for r in rows)

        # Prefill from hit pulls GLEIF parents as unverified linked edges
        prefill = build_prefill_from_hit(
            name="Example Subsidiary JSC",
            source_id="uk_csl",
            record_id="TST001",
            record={"raw_fields": {"remarks": ""}},
            registry_dir=d,
        )
        edge_froms = {e["from"] for e in prefill["linked_edges"]}
        assert "Example Direct Parent LLC" in edge_froms
        assert "Example Ultimate Holding" in edge_froms
        assert "offline records" in prefill["label"].lower()

        # Panel surfaces them as Source 3
        panel = build_ownership_panel_data(
            entity_name="Example Subsidiary JSC",
            entity_type="organisation",
            registry_rows=rows,
            screen_fn=lambda name, etype: {"tier": "NO_MATCH"},
        )
        assert panel is not None
        assert any(it["order"] == 3 and it["party"] == "Example Direct Parent LLC" for it in panel["items"])


def test_bods_local_cache_lookup():
    clear_registry_cache()
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        stmt = {
            "subject": {"name": "Alpha Airport Holdings"},
            "interestedParty": {"name": "Jane Example"},
            "statementDate": "2026-10-15",
        }
        (d / "bods_sample.jsonl").write_text(json.dumps(stmt) + "\n", encoding="utf-8")

        rows = lookup_registry_relationships("Alpha Airport Holdings", registry_dir=d)
        assert len(rows) == 1
        assert rows[0]["owner"] == "Jane Example"
        assert "Open Ownership" in rows[0]["source"]
        assert rows[0]["date"] == "2026-10-15"


def test_gleif_url_allowlist_enforced():
    from modules.registries.local_cache import _is_allowed_gleif_url

    assert _is_allowed_gleif_url("https://api.gleif.org/api/v1/lei-records/253400MSLG0NS4C3NB96") is True
    assert _is_allowed_gleif_url("http://api.gleif.org/api/v1/lei-records/253400MSLG0NS4C3NB96") is False
    assert _is_allowed_gleif_url("https://evil.example.com/api/v1/lei-records") is False


def test_ownership_sources_config_and_user_text_parity():
    from modules.common.user_text import friendly_source_name
    from modules.registries.local_cache import (
        fetch_mca_from_datagov,
        get_ownership_sources_status,
        load_ownership_sources_config,
    )

    sources = load_ownership_sources_config()
    ids = {s["id"] for s in sources}
    assert ids == {
        "gleif_golden_copy",
        "open_ownership_bods",
        "in_mca_master",
        "us_sec_edgar",
        "in_sebi_debarred",
        "in_nse_reg31",
        "in_bse_reg31",
    }
    for sid in ids:
        assert friendly_source_name(sid) != "Details unavailable", f"Missing user_text for {sid}"

    mca = next(s for s in sources if s["id"] == "in_mca_master")
    assert mca["landing_page"] == "https://www.data.gov.in/catalog/company-master-data"

    with tempfile.TemporaryDirectory() as td:
        st_rows = get_ownership_sources_status(registry_dir=Path(td))
        assert len(st_rows) == 7
        assert all(r["status"] == "Not downloaded yet" for r in st_rows)

        res = fetch_mca_from_datagov("Example Ltd", registry_dir=Path(td))
        assert res["ok"] is True
        assert "data.gov.in/catalog/company-master-data" in res["message"]
