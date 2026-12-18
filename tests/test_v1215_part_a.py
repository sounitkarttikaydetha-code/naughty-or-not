"""Tests for v1.2.15 Part A (FollowTheMoney data layer, provenance, graph, export, migration, mutation)."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3

import pytest

from modules.engine.engine import PythonEngine
from modules.engine.loader import load_source_ftm_entities
from modules.ftm import StatementStore, deterministic_entity_id, ftm_model
from modules.ftm.exporter import export_ownership_ftm_json, export_screening_ftm_json
from modules.ftm.mappers import map_sanctions_entity_to_ftm
from modules.ftm.migrate import migrate_existing_data_to_ftm
from modules.ownership.engine import UBOEngine
from modules.ownership.models import ControlRelation, Counterparty, Holding, KeyPerson
from modules.screening.profiles import build_consolidated_profiles


ALL_SOURCES = [
    "us_ofac",
    "us_csl",
    "uk_csl",
    "eu_csl",
    "un_csl",
    "in_mha_first_schedule",
    "in_mha_fourth_schedule",
    "in_mha_unlawful_assoc",
    "bis_aircraft",
    "eu_air_safety",
    "faa_iasa",
    "fatf",
]


def test_a1_all_sources_load_into_valid_ftm_entities_with_provenance(tmp_path: Path):
    store = StatementStore(db_path=tmp_path / "ftm_test.db")
    for src in ALL_SOURCES:
        proxies = load_source_ftm_entities(src, store=store)
        assert len(proxies) > 0, f"Expected FtM entities for {src}"
        first = proxies[0]
        assert first.id
        assert first.schema.name in ftm_model.schemata
        expected_schemas = ("Sanction", "Risk") if src == "fatf" else ("Sanction",)
        assert any(p.schema.name in expected_schemas for p in proxies), f"Expected {expected_schemas} entity for {src}"
        if src != "fatf":
            assert any(
                p.schema.name == "Identification" and p.get("recordId")
                for p in proxies
            ), f"Expected original recordId Identification for {src}"

        stmts = store.get_statements(entity_id=first.id)
        assert stmts, f"Expected stored statements for {src}"
        assert all(s.dataset == src and s.first_seen and s.last_seen for s in stmts)


def test_a2_strong_evidence_merge_decisions_and_history(tmp_path: Path):
    store = StatementStore(db_path=tmp_path / "ftm_hist.db")
    p1 = map_sanctions_entity_to_ftm(
        dataset="us_ofac",
        source_id="1001",
        name="IVANOV, Ivan",
        entity_type="person",
        birth_dates=["1975-01-01"],
        programs=["RUSSIA"],
    )
    store.upsert_entities(p1, dataset="us_ofac", seen_at="2026-10-01T00:00:00Z")
    store.upsert_entities(p1, dataset="us_ofac", seen_at="2026-12-01T00:00:00Z")
    hist = store.get_listing_history(p1[0].id, last_screened_at="2026-11-01T00:00:00Z")
    assert hist["first_seen"] == "2026-10-01T00:00:00Z"
    assert hist["last_seen"] == "2026-12-01T00:00:00Z"
    assert hist["updated_since_last"] is True

    # Same name, different DOB must NEVER merge
    r1 = {
        "best_hit": {
            "tier": "POTENTIAL_MATCH",
            "score": 0.9,
            "primary_name": "IVANOV, Ivan",
            "matched_name": "IVANOV, Ivan",
            "source_list": "us_ofac",
            "source_id": "1001",
            "entity_type": "person",
            "entity": {"name": "IVANOV, Ivan", "raw_fields": {"remarks": "DOB 1975-01-01"}},
        }
    }
    r2 = {
        "best_hit": {
            "tier": "POTENTIAL_MATCH",
            "score": 0.9,
            "primary_name": "IVANOV, Ivan",
            "matched_name": "IVANOV, Ivan",
            "source_list": "uk_csl",
            "source_id": "RUS999",
            "entity_type": "person",
            "entity": {"name": "IVANOV, Ivan", "raw_fields": {"DOB": "1982-05-05"}},
        }
    }
    profs = build_consolidated_profiles({"us_ofac": r1, "uk_csl": r2}, history_db_path=tmp_path / "phist.db")
    assert len(profs) == 2


def test_a3_ownership_graph_in_ftm_preserves_verdicts(tmp_path: Path):
    eng = UBOEngine()
    cp = Counterparty(name="Alpha Test Ltd", jurisdiction="India", registration_number="U12345MH2020PTC123456")
    holdings = [
        Holding(shareholder_name="Beta Holding", entity_name="Alpha Test Ltd", share_pct=60.0),
        Holding(shareholder_name="Blocked Owner", entity_name="Beta Holding", share_pct=50.0, entity_type="person", is_blocked=True, blocked_source="us_ofac"),
    ]
    kps = [KeyPerson(name="Director One", target_name="Alpha Test Ltd", role="director")]
    ctrls = [ControlRelation(controller_name="Beta Holding", target_name="Alpha Test Ltd", control_type="board_seat")]
    res = eng.evaluate_structure(cp, holdings, key_persons=kps, control_relations=ctrls, auto_screen=False)

    store = StatementStore(db_path=tmp_path / "ftm_ubo.db")
    proxies = eng.to_ftm_graph(res, persist=True, store=store)
    schemas = {p.schema.name for p in proxies}
    assert {"Company", "Person", "Ownership", "Directorship", "Control"}.issubset(schemas)
    meta = store.get_clearance_meta(f"ownership:{res.target_name}", "ubo_verdicts")
    assert len(meta) == 1
    assert res.ofac_verdict["criteria_met"] is True


def test_a4_admin_only_ftm_json_export_and_lossless_migration(tmp_path: Path):
    with pytest.raises(PermissionError):
        export_screening_ftm_json("Test", {}, is_admin=False)

    store = StatementStore(db_path=tmp_path / "ftm_exp.db")
    out_json = export_screening_ftm_json(
        "Test",
        {
            "us_ofac": {
                "best_hit": {
                    "tier": "POTENTIAL_MATCH",
                    "source_list": "us_ofac",
                    "source_id": "17018",
                    "primary_name": "SBERBANK OF RUSSIA",
                    "entity_type": "business",
                    "entity": {"name": "SBERBANK OF RUSSIA", "sourceData": {"program": ["RUSSIA"]}},
                }
            }
        },
        is_admin=True,
        store=store,
    )
    parsed = json.loads(out_json)
    assert parsed["format"] == "followthemoney"
    assert parsed["entity_count"] >= 3

    # Lossless migration proof
    src_db = tmp_path / "screening.db"
    con = sqlite3.connect(str(src_db))
    con.executescript(
        """
        CREATE TABLE searches (id INTEGER PRIMARY KEY, query TEXT, overall_tier TEXT);
        INSERT INTO searches (query, overall_tier) VALUES ('Sberbank', 'POTENTIAL_MATCH'), ('Adani', 'NO_MATCH');
        CREATE TABLE consolidated_profiles (profile_id TEXT PRIMARY KEY, primary_name TEXT);
        INSERT INTO consolidated_profiles VALUES ('PROF-ABC', 'SBERBANK');
        CREATE TABLE ownership_checks (check_id TEXT PRIMARY KEY, counterparty_name TEXT);
        INSERT INTO ownership_checks VALUES ('CHK-1', 'Alpha Test Ltd');
        CREATE TABLE ownership_parties (check_id TEXT, party_name TEXT, target_name TEXT, share_pct REAL, entity_type TEXT);
        INSERT INTO ownership_parties VALUES ('CHK-1', 'Beta Ltd', 'Alpha Test Ltd', 55.0, 'company');
        """
    )
    con.commit()
    con.close()

    mig_store = StatementStore(db_path=tmp_path / "ftm_mig.db")
    rep = migrate_existing_data_to_ftm(screening_db_path=src_db, store=mig_store)
    assert rep["parity_ok"] is True
    assert rep["source_counts"] == {"searches": 2, "profiles": 1, "ownership_checks": 1}
    assert rep["source_hashes"] == rep["migrated_hashes"]


def test_a5_mutation_breaking_loader_schema_mapping_fails(monkeypatch):
    import modules.ftm.mappers as mappers

    good = map_sanctions_entity_to_ftm(dataset="us_ofac", source_id="1", name="Test Person", entity_type="person")
    assert good[0].schema.name == "Person"

    monkeypatch.setattr(mappers, "_choose_schema", lambda _et: "Asset")
    bad = map_sanctions_entity_to_ftm(dataset="us_ofac", source_id="1", name="Test Person", entity_type="person")
    assert bad[0].schema.name != "Person"
