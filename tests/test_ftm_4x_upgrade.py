"""Tests for FollowTheMoney 4.13.0 upgrade: Control, Territory+Risk, 4.x Statements/Datasets, and migration/rollback."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from modules.ftm import StatementStore, ftm_model
from modules.ftm.bridge import sync_territory_risks_to_ftm
from modules.ftm.exporter import export_screening_ftm_json
from modules.ftm.mappers import map_fatf_record_to_ftm, map_ownership_graph_to_ftm
from modules.ftm.migrate import migrate_ftm_store_3x_to_4x, rollback_ftm_store


def test_control_schema_used_for_sop_control_rights(tmp_path):
    store = StatementStore(tmp_path / "ftm.db")
    proxies = map_ownership_graph_to_ftm(
        check_id="chk-1",
        counterparty_name="Target Corp",
        control_relations=[
            {
                "controller_name": "Holding Trust",
                "target_name": "Target Corp",
                "control_type": "board_appointment",
                "description": "Right to appoint majority of board",
                "legal_basis": "Shareholders Agreement s.4",
            }
        ],
    )
    controls = [p for p in proxies if p.schema.name == "Control"]
    assert len(controls) == 1
    c = controls[0]
    assert "board_appointment" in c.get("controlType")
    assert "Shareholders Agreement s.4" in c.get("legalBasis")
    written = store.upsert_entities(proxies, dataset="ownership:chk-1")
    assert written > 0
    store.set_clearance_meta(c.id, "control_verification", {"verified": True, "reviewer": "analyst"})
    assert store.get_clearance_meta(c.id, "control_verification")[0]["payload"]["verified"] is True


def test_territory_and_risk_entities(tmp_path):
    store = StatementStore(tmp_path / "ftm.db")
    fatf_proxies = map_fatf_record_to_ftm("Myanmar", "Black List", publication_date="2026-10-01", source_url="https://www.fatf-gafi.org/")
    assert {p.schema.name for p in fatf_proxies} == {"Territory", "Risk"}
    risk_p = next(p for p in fatf_proxies if p.schema.name == "Risk")
    assert "FATF Black List" in risk_p.get("program")
    assert "https://www.fatf-gafi.org/" in risk_p.get("programUrl")

    written = sync_territory_risks_to_ftm(
        country_name="Iran",
        iso2="IR",
        fatf_status="Black List",
        fatf_url="https://www.fatf-gafi.org/",
        eu_high_risk=True,
        eu_act_ref="Regulation (EU) 2016/1675",
        eu_url="https://eur-lex.europa.eu/",
        comprehensive_sanctions=[{"authority": "US OFAC", "program": "Iranian Transactions", "source_url": "https://ofac.treasury.gov/"}],
        store=store,
    )
    assert written > 0
    stmts = store.get_statements(dataset="territory_risk")
    assert any(s.schema == "Territory" for s in stmts)
    assert any(s.schema == "Risk" for s in stmts)
    assert all(s.statement_id for s in stmts)
    assert any(d["name"] == "territory_risk" for d in store.get_datasets())


def test_3x_to_4x_migration_with_hashes_and_rollback(tmp_path):
    db_path = tmp_path / "ftm_statements.db"
    # Create a legacy 3.5.9-schema SQLite DB without 4.x columns or ftm_datasets
    con = sqlite3.connect(str(db_path))
    con.executescript(
        """
        CREATE TABLE ftm_statements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_id TEXT NOT NULL,
            canonical_id TEXT NOT NULL,
            schema TEXT NOT NULL,
            prop TEXT NOT NULL,
            value TEXT NOT NULL,
            dataset TEXT NOT NULL,
            first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL,
            UNIQUE(entity_id, prop, value, dataset)
        );
        CREATE TABLE ftm_resolver_decisions (
            canonical_id TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            decision TEXT NOT NULL,
            rule_name TEXT NOT NULL,
            evidence_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY(canonical_id, entity_id)
        );
        CREATE TABLE ftm_clearance_meta (
            entity_id TEXT NOT NULL,
            meta_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(entity_id, meta_type)
        );
        INSERT INTO ftm_statements (entity_id, canonical_id, schema, prop, value, dataset, first_seen, last_seen)
        VALUES ('cc-uk-1', 'PROF-1', 'Person', 'name', 'Test Person', 'uk_csl', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z');
        INSERT INTO ftm_resolver_decisions VALUES ('PROF-1', 'cc-uk-1', 'merge', 'un_ref', '{}', '2026-12-01T00:00:00Z');
        INSERT INTO ftm_clearance_meta VALUES ('PROF-1', 'consolidated_profile', '{"profile_id":"PROF-1"}', '2026-12-01T00:00:00Z');
        """
    )
    con.commit()
    con.close()

    res = migrate_ftm_store_3x_to_4x(db_path=db_path)
    assert res["parity_ok"] is True
    assert res["source_counts"] == {"statements": 1, "resolver_decisions": 1, "clearance_meta": 1}
    assert res["migrated_counts"]["statements"] == 1
    assert res["migrated_counts"]["datasets"] == 1
    assert res["source_hash"] == res["migrated_hash"]

    store = StatementStore(db_path)
    stmts = store.get_statements(entity_id="cc-uk-1")
    assert len(stmts) == 1
    assert stmts[0].statement_id
    assert stmts[0].prop_type == "name"

    # Rollback to rc3 backup
    assert rollback_ftm_store(store=store) is True
    bcon = sqlite3.connect(str(db_path))
    cols = {r[1] for r in bcon.execute("PRAGMA table_info(ftm_statements)").fetchall()}
    bcon.close()
    assert "statement_id" not in cols


def test_exporter_reports_413_version(tmp_path):
    store = StatementStore(tmp_path / "ftm.db")
    payload = export_screening_ftm_json(
        "Test Entity",
        {
            "uk_csl": {
                "red_hits": [
                    {
                        "source_list": "uk_csl",
                        "source_id": "UK-1",
                        "primary_name": "Test Entity",
                        "entity_type": "business",
                        "entity": {"name": "Test Entity", "entityType": "business", "sourceData": {}},
                    }
                ]
            }
        },
        is_admin=True,
        store=store,
    )
    assert '"ftm_version": "4.13.0"' in payload
