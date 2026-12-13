"""
PostgreSQL Repository, Alembic Migrations, Append-Only Triggers, Role Revocation,
and v1.2.x SQLite -> PostgreSQL Lossless Import Tests (Part C).
"""
import gc
import hashlib
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Optional

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from starlette.testclient import TestClient

from canary.adapters.identity.oidc_client import MockOIDCProvider
from canary.adapters.storage.migrations.import_v1_postgres import (
    canonical_rows_hash,
    import_v1_sqlite_to_postgres,
)
from canary.adapters.storage.postgres_repo import PostgresRepository
from canary.adapters.storage.sqlite_repo import SQLiteRepository

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TEST_PG_URL = "postgresql://postgres:canary_local_dev_pw@127.0.0.1:5432/canary"


def _get_pg_dsn() -> Optional[str]:
    dsn = os.environ.get("CANARY_TEST_POSTGRES_URL") or os.environ.get("CANARY_DATABASE_URL") or DEFAULT_TEST_PG_URL
    try:
        conn = psycopg.connect(dsn, connect_timeout=2)
        conn.close()
        return dsn
    except Exception:
        return None


PG_DSN = _get_pg_dsn()
pytestmark = pytest.mark.skipif(PG_DSN is None, reason="Local PostgreSQL container not reachable on 127.0.0.1:5432")


def _alembic_cfg(dsn: str) -> Config:
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "canary" / "adapters" / "storage" / "alembic"))
    sa_url = dsn.replace("postgresql://", "postgresql+psycopg://", 1)
    cfg.set_main_option("sqlalchemy.url", sa_url)
    return cfg


def test_01_alembic_upgrade_and_downgrade():
    """Verify Alembic migrations up and down cleanly create and tear down all tables."""
    assert PG_DSN is not None
    cfg = _alembic_cfg(PG_DSN)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")

    with psycopg.connect(PG_DSN) as conn:
        rows = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
        ).fetchall()
        tables = {r[0] for r in rows}

    for expected in (
        "screening_log",
        "screening_hits",
        "ownership_checks",
        "ownership_parties",
        "ownership_audit_log",
        "source_events",
        "manual_checks",
        "batch_screening_log",
        "records",
        "alembic_version",
    ):
        assert expected in tables, f"Table {expected} missing after upgrade head"

    command.downgrade(cfg, "base")
    with psycopg.connect(PG_DSN) as conn:
        rows = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename != 'alembic_version'"
        ).fetchall()
        assert len(rows) == 0, f"Tables left behind after downgrade base: {rows}"

    command.upgrade(cfg, "head")


def test_02_append_only_triggers_and_role_privileges_reject_update_delete():
    """Verify PostgreSQL triggers and canary_app role reject UPDATE and DELETE on all append-only tables."""
    assert PG_DSN is not None
    repo = PostgresRepository(PG_DSN)

    log_id = repo.append_screening_log({
        "user_id": "pg_tester",
        "inputs": "Sberbank",
        "result": "POTENTIAL_MATCH",
        "score": 0.8123,
        "duration_ms": 12,
        "hits": [{"source": "us_ofac", "source_id": "18715", "tier": "POTENTIAL_MATCH", "score": 0.8123}],
    })
    assert log_id > 0

    chk = repo.create_ownership_check(
        target_name="PG Append Entity",
        prepared_by="pg_analyst",
        holdings=[{"shareholder_name": "Parent Co", "entity_name": "PG Append Entity", "share_pct": 55.0}],
        ofac_verdict="CLEAR",
    )
    assert chk["id"] > 0
    assert chk["prepared_record"].startswith("Prepared by pg_analyst at ")

    audit_id = repo.append_ownership_audit(chk["id"], "pg_analyst", "CREATE", "", "Prepared", "Created")
    assert audit_id > 0
    ev_id = repo.append_source_event("us_ofac", "refresh", "OK", "Synced", 1000, "sha256abc")
    assert ev_id > 0
    mc = repo.save_manual_check("pg_analyst", "PG Append Entity", "us_ofac", "No match", "Verified")
    assert mc["id"] > 0

    # Verify trigger rejects UPDATE and DELETE on all 7 append-only tables
    update_queries = [
        f"UPDATE screening_log SET result = 'TAMPERED' WHERE id = {log_id}",
        f"UPDATE screening_hits SET tier = 'NO_MATCH' WHERE log_id = {log_id}",
        f"UPDATE ownership_checks SET status = 'TAMPERED' WHERE id = {chk['id']}",
        f"UPDATE ownership_parties SET direct_pct = 0.0 WHERE check_id = {chk['id']}",
        f"UPDATE ownership_audit_log SET comment = 'TAMPERED' WHERE id = {audit_id}",
        f"UPDATE source_events SET status = 'ERR' WHERE id = {ev_id}",
        f"UPDATE manual_checks SET result = 'TAMPERED' WHERE id = {mc['id']}",
    ]
    delete_queries = [
        f"DELETE FROM screening_log WHERE id = {log_id}",
        f"DELETE FROM screening_hits WHERE log_id = {log_id}",
        f"DELETE FROM ownership_checks WHERE id = {chk['id']}",
        f"DELETE FROM ownership_parties WHERE check_id = {chk['id']}",
        f"DELETE FROM ownership_audit_log WHERE id = {audit_id}",
        f"DELETE FROM source_events WHERE id = {ev_id}",
        f"DELETE FROM manual_checks WHERE id = {mc['id']}",
    ]
    for sql in update_queries + delete_queries:
        with pytest.raises(psycopg.errors.RaiseException) as exc_info:
            with repo.connection() as conn:
                conn.execute(sql)
        assert "append-only" in str(exc_info.value).lower()

    # Verify canary_app role does NOT have UPDATE or DELETE privileges on append-only tables
    with repo.connection() as conn:
        for tbl in (
            "screening_log",
            "screening_hits",
            "ownership_checks",
            "ownership_parties",
            "ownership_audit_log",
            "source_events",
            "manual_checks",
        ):
            privs = conn.execute(
                """
                SELECT
                    has_table_privilege('canary_app', %s, 'INSERT') AS can_insert,
                    has_table_privilege('canary_app', %s, 'SELECT') AS can_select,
                    has_table_privilege('canary_app', %s, 'UPDATE') AS can_update,
                    has_table_privilege('canary_app', %s, 'DELETE') AS can_delete
                """,
                (tbl, tbl, tbl, tbl),
            ).fetchone()
            assert privs["can_insert"] is True
            assert privs["can_select"] is True
            assert privs["can_update"] is False, f"canary_app must not have UPDATE on {tbl}"
            assert privs["can_delete"] is False, f"canary_app must not have DELETE on {tbl}"


def test_03_interface_parity_sqlite_vs_postgres(tmp_path):
    """Verify SQLiteRepository and PostgresRepository support identical interface and return shapes."""
    assert PG_DSN is not None
    sqlite_repo = SQLiteRepository(tmp_path / "parity.db")
    pg_repo = PostgresRepository(PG_DSN)

    for repo in (sqlite_repo, pg_repo):
        lid = repo.append_screening_log({
            "user_id": "u1",
            "auth_provider": "oidc",
            "inputs": "Aeroflot",
            "result": "POTENTIAL_MATCH",
            "score": 0.91,
            "duration_ms": 20,
        })
        assert isinstance(lid, int) and lid > 0

        chk = repo.create_ownership_check("Parity Corp", "u1", holdings=[{"shareholder_name": "S1", "share_pct": 51.0}])
        assert chk["target_name"] == "Parity Corp"
        assert chk["prepared_by"] == "u1"
        assert chk["status"] == "Prepared"
        fetched = repo.get_ownership_check(chk["id"])
        assert fetched is not None and fetched["target_name"] == "Parity Corp"

        mc = repo.save_manual_check("u1", "Parity Corp", "us_ofac", "No match", "Checked")
        assert mc["entity_name"] == "Parity Corp"
        listed = repo.list_manual_checks("Parity Corp")
        assert len(listed) >= 1

        repo.save_batch("batch-parity-1", "u1", [{"query": "Aeroflot", "tier": "POTENTIAL_MATCH"}])
        b = repo.get_batch("batch-parity-1")
        assert b is not None and b["total_items"] == 1


def test_04_lossless_v1_sqlite_to_postgres_import():
    """Import a v1.2.x SQLite fixture into PostgreSQL and verify counts, row hashes, and unchanged source."""
    assert PG_DSN is not None
    cfg = _alembic_cfg(PG_DSN)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    pg_repo = PostgresRepository(PG_DSN, run_migrations=False)

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        v1_path = Path(tf.name)

    try:
        conn_v1 = sqlite3.connect(str(v1_path))
        conn_v1.executescript(
            """
            CREATE TABLE screening_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                windows_user TEXT,
                machine_name TEXT,
                mode TEXT,
                search_type TEXT,
                query_type TEXT,
                source TEXT,
                inputs TEXT,
                result TEXT,
                top_match TEXT,
                score REAL,
                duration_ms INTEGER,
                comment TEXT,
                report_file_name TEXT
            );
            CREATE TABLE screening_hits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                log_id INTEGER,
                source TEXT,
                source_id TEXT,
                tier TEXT,
                score REAL,
                matched_name TEXT,
                primary_name TEXT,
                reason_code TEXT,
                is_top_hit INTEGER
            );
            CREATE TABLE ownership_checks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_name TEXT,
                timestamp TEXT,
                status TEXT,
                preparer TEXT,
                reviewer TEXT,
                ofac_verdict TEXT,
                data_json TEXT
            );
            CREATE TABLE ownership_parties (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                check_id INTEGER,
                party_name TEXT,
                entity_type TEXT,
                direct_pct REAL,
                effective_pct REAL,
                is_blocked INTEGER,
                blocked_source TEXT,
                disposition TEXT
            );
            CREATE TABLE source_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                source_id TEXT,
                event_type TEXT,
                status TEXT,
                details TEXT,
                record_count INTEGER,
                content_hash TEXT
            );
            CREATE TABLE records (
                source_id TEXT,
                record_id TEXT,
                primary_name TEXT,
                entity_type TEXT,
                payload_json TEXT,
                updated_at TEXT,
                PRIMARY KEY (source_id, record_id)
            );
            INSERT INTO screening_logs (timestamp, windows_user, mode, search_type, inputs, result, score, duration_ms)
            VALUES ('2026-12-01T10:00:00Z', 'DOM\\alice', 'screened', 'Organisation', 'Sberbank', 'POTENTIAL_MATCH', 0.8123, 35);
            INSERT INTO screening_logs (timestamp, windows_user, mode, search_type, source, inputs, result, top_match, score, duration_ms, comment)
            VALUES ('2026-12-01T10:05:00Z', 'DOM\\alice', 'manual', 'manual_check', 'us_ofac', '{"name":"Acme"}', 'No match', 'Acme', 0.0, 0, 'Verified clean');
            INSERT INTO screening_hits (log_id, source, source_id, tier, score, matched_name, primary_name, reason_code, is_top_hit)
            VALUES (1, 'us_ofac', '18715', 'POTENTIAL_MATCH', 0.8123, 'Sberbank', 'SBERBANK', 'score_and_core_name', 1);
            INSERT INTO ownership_checks (target_name, timestamp, status, preparer, ofac_verdict, data_json)
            VALUES ('Test HoldCo', '2026-12-01T11:00:00Z', 'Prepared', 'DOM\\bob', 'CLEAR', '[]');
            INSERT INTO ownership_parties (check_id, party_name, entity_type, direct_pct, effective_pct, is_blocked, blocked_source, disposition)
            VALUES (1, 'OwnerCo', 'company', 55.0, 55.0, 0, '', 'Unresolved');
            INSERT INTO source_events (timestamp, source_id, event_type, status, details, record_count, content_hash)
            VALUES ('2026-12-01T08:00:00Z', 'us_ofac', 'refresh', 'OK', 'Loaded SDN', 15000, 'hash123');
            INSERT INTO records (source_id, record_id, primary_name, entity_type, payload_json, updated_at)
            VALUES ('us_ofac', '18715', 'SBERBANK', 'organisation', '{"id":"18715"}', '2026-12-01');
            """
        )
        conn_v1.commit()

        expected_sl_hash = canonical_rows_hash(
            conn_v1.execute("SELECT windows_user, mode, inputs, result, round(score, 4), duration_ms FROM screening_logs ORDER BY id ASC").fetchall()
        )
        expected_hits_hash = canonical_rows_hash(
            conn_v1.execute("SELECT source, source_id, tier, round(score, 4), matched_name, primary_name, reason_code, is_top_hit FROM screening_hits ORDER BY id ASC").fetchall()
        )
        expected_oc_hash = canonical_rows_hash(
            conn_v1.execute("SELECT target_name, preparer, ofac_verdict FROM ownership_checks ORDER BY id ASC").fetchall()
        )
        expected_op_hash = canonical_rows_hash(
            conn_v1.execute("SELECT party_name, entity_type, round(direct_pct, 4), round(effective_pct, 4), is_blocked FROM ownership_parties ORDER BY id ASC").fetchall()
        )
        expected_rec_hash = canonical_rows_hash(
            conn_v1.execute("SELECT source_id, record_id, primary_name, entity_type, payload_json, updated_at FROM records ORDER BY source_id, record_id").fetchall()
        )
        conn_v1.close()

        sha_before = hashlib.sha256(v1_path.read_bytes()).hexdigest()
        counts = import_v1_sqlite_to_postgres(v1_path, pg_repo)
        sha_after = hashlib.sha256(v1_path.read_bytes()).hexdigest()
        assert sha_before == sha_after, "Source SQLite file was mutated during PostgreSQL import!"

        assert counts["screening_logs"] == 2
        assert counts["manual_checks"] == 1
        assert counts["screening_hits"] == 1
        assert counts["ownership_checks"] == 1
        assert counts["ownership_parties"] == 1
        assert counts["source_events"] == 1
        assert counts["records"] == 1

        with pg_repo.connection() as pg:
            got_sl_hash = canonical_rows_hash(
                (r["user_id"], r["mode"], r["inputs"], r["result"], round(float(r["score"]), 4), r["duration_ms"])
                for r in pg.execute("SELECT user_id, mode, inputs, result, score, duration_ms FROM screening_log ORDER BY id ASC").fetchall()
            )
            got_hits_hash = canonical_rows_hash(
                (r["source"], r["source_id"], r["tier"], round(float(r["score"]), 4), r["matched_name"], r["primary_name"], r["reason_code"], r["is_top_hit"])
                for r in pg.execute("SELECT source, source_id, tier, score, matched_name, primary_name, reason_code, is_top_hit FROM screening_hits ORDER BY id ASC").fetchall()
            )
            got_oc_hash = canonical_rows_hash(
                (r["target_name"], r["prepared_by"], r["ofac_verdict"])
                for r in pg.execute("SELECT target_name, prepared_by, ofac_verdict FROM ownership_checks ORDER BY id ASC").fetchall()
            )
            got_op_hash = canonical_rows_hash(
                (r["party_name"], r["entity_type"], round(float(r["direct_pct"]), 4), round(float(r["effective_pct"]), 4), r["is_blocked"])
                for r in pg.execute("SELECT party_name, entity_type, direct_pct, effective_pct, is_blocked FROM ownership_parties ORDER BY id ASC").fetchall()
            )
            got_rec_hash = canonical_rows_hash(
                (r["source_id"], r["record_id"], r["primary_name"], r["entity_type"], r["payload_json"], r["updated_at"])
                for r in pg.execute("SELECT source_id, record_id, primary_name, entity_type, payload_json, updated_at FROM records ORDER BY source_id, record_id").fetchall()
            )

        assert got_sl_hash == expected_sl_hash
        assert got_hits_hash == expected_hits_hash
        assert got_oc_hash == expected_oc_hash
        assert got_op_hash == expected_op_hash
        assert got_rec_hash == expected_rec_hash
    finally:
        gc.collect()
        if v1_path.exists():
            try:
                v1_path.unlink()
            except OSError:
                pass


def test_05_api_endpoints_against_postgresql(monkeypatch):
    """Run API screening, ownership, manual check, and batch flows backed by PostgreSQL."""
    assert PG_DSN is not None
    import canary.interfaces.api.app as api_mod

    pg_repo = PostgresRepository(PG_DSN)
    monkeypatch.setattr(api_mod, "_REPO", pg_repo)
    monkeypatch.setattr(api_mod._SCREENING_SVC, "_repo", pg_repo)
    monkeypatch.setattr(api_mod._OWNERSHIP_SVC, "_repo", pg_repo)

    client = TestClient(api_mod.app)
    token = MockOIDCProvider().issue_token("pg_api_user", ["Screener"])
    headers = {"Authorization": f"Bearer {token}"}

    r1 = client.post("/api/v1/screen", json={"query": "Sberbank", "query_type": "organisation"}, headers=headers)
    assert r1.status_code == 200
    assert r1.json()["overall_tier"] == "POTENTIAL_MATCH"

    r2 = client.post("/api/v1/ownership", json={
        "target_name": "PG API HoldCo",
        "holdings": [{"shareholder_name": "Parent", "entity_name": "PG API HoldCo", "share_pct": 60.0}],
    }, headers=headers)
    assert r2.status_code == 200
    assert r2.json()["prepared_by"] == "pg_api_user"

    r3 = client.post("/api/v1/manual-checks", json={
        "entity_name": "PG API HoldCo",
        "source": "us_ofac",
        "result": "No match",
        "comment": "Checked via PG",
    }, headers=headers)
    assert r3.status_code == 200

    r4 = client.get("/api/v1/manual-checks", params={"entity_name": "PG API HoldCo"}, headers=headers)
    assert r4.status_code == 200
    assert len(r4.json()["checks"]) >= 1
