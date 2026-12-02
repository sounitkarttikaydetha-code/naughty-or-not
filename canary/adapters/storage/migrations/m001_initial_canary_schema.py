"""Migration 001: Initial Canary v2 schema with append-only audit triggers."""
import sqlite3
from canary.adapters.storage.migrations.runner import register_migration


def up(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS screening_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            user_id TEXT NOT NULL,
            auth_provider TEXT NOT NULL DEFAULT 'oidc',
            inputs TEXT NOT NULL,
            result TEXT NOT NULL,
            score REAL NOT NULL DEFAULT 0.0,
            duration_ms INTEGER NOT NULL DEFAULT 0
        );

        CREATE TRIGGER IF NOT EXISTS trg_screening_log_no_update
        BEFORE UPDATE ON screening_log
        BEGIN
            SELECT RAISE(ABORT, 'append-only: screening_log cannot be updated');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_screening_log_no_delete
        BEFORE DELETE ON screening_log
        BEGIN
            SELECT RAISE(ABORT, 'append-only: screening_log cannot be deleted');
        END;

        CREATE TABLE IF NOT EXISTS ownership_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_name TEXT NOT NULL,
            timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            status TEXT NOT NULL DEFAULT 'DRAFT',
            preparer_id TEXT NOT NULL,
            reviewer_id TEXT,
            review_comment TEXT,
            ofac_verdict TEXT,
            holdings_json TEXT DEFAULT '[]'
        );

        CREATE TABLE IF NOT EXISTS ownership_audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            check_id INTEGER NOT NULL,
            actor_id TEXT NOT NULL,
            action TEXT NOT NULL,
            from_status TEXT NOT NULL DEFAULT '',
            to_status TEXT NOT NULL,
            comment TEXT NOT NULL DEFAULT ''
        );

        CREATE TRIGGER IF NOT EXISTS trg_ownership_audit_no_update
        BEFORE UPDATE ON ownership_audit_log
        BEGIN
            SELECT RAISE(ABORT, 'append-only: ownership_audit_log cannot be updated');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_ownership_audit_no_delete
        BEFORE DELETE ON ownership_audit_log
        BEGIN
            SELECT RAISE(ABORT, 'append-only: ownership_audit_log cannot be deleted');
        END;

        CREATE TABLE IF NOT EXISTS batch_screening_log (
            batch_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            user_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'COMPLETED',
            total_items INTEGER NOT NULL DEFAULT 0,
            results_json TEXT NOT NULL DEFAULT '[]'
        );

        CREATE TABLE IF NOT EXISTS records (
            source_id TEXT NOT NULL,
            record_id TEXT NOT NULL,
            primary_name TEXT NOT NULL,
            entity_type TEXT NOT NULL DEFAULT 'unknown',
            payload_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (source_id, record_id)
        );
        """
    )


def down(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        DROP TRIGGER IF EXISTS trg_screening_log_no_update;
        DROP TRIGGER IF EXISTS trg_screening_log_no_delete;
        DROP TRIGGER IF EXISTS trg_ownership_audit_no_update;
        DROP TRIGGER IF EXISTS trg_ownership_audit_no_delete;
        DROP TABLE IF EXISTS records;
        DROP TABLE IF EXISTS batch_screening_log;
        DROP TABLE IF EXISTS ownership_audit_log;
        DROP TABLE IF EXISTS ownership_checks;
        DROP TABLE IF EXISTS screening_log;
        """
    )


register_migration(1, up, down)
