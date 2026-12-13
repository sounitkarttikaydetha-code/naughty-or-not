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
            mode TEXT NOT NULL DEFAULT 'screened',
            search_type TEXT NOT NULL DEFAULT 'organisation',
            inputs TEXT NOT NULL,
            result TEXT NOT NULL,
            score REAL NOT NULL DEFAULT 0.0,
            duration_ms INTEGER NOT NULL DEFAULT 0,
            list_dates_json TEXT NOT NULL DEFAULT '{}'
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

        CREATE TABLE IF NOT EXISTS screening_hits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            log_id INTEGER NOT NULL,
            source TEXT NOT NULL,
            source_id TEXT NOT NULL DEFAULT '',
            tier TEXT NOT NULL DEFAULT 'NO_MATCH',
            score REAL NOT NULL DEFAULT 0.0,
            matched_name TEXT NOT NULL DEFAULT '',
            primary_name TEXT NOT NULL DEFAULT '',
            reason_code TEXT NOT NULL DEFAULT '',
            is_top_hit INTEGER NOT NULL DEFAULT 0
        );

        CREATE TRIGGER IF NOT EXISTS trg_screening_hits_no_update
        BEFORE UPDATE ON screening_hits
        BEGIN
            SELECT RAISE(ABORT, 'append-only: screening_hits cannot be updated');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_screening_hits_no_delete
        BEFORE DELETE ON screening_hits
        BEGIN
            SELECT RAISE(ABORT, 'append-only: screening_hits cannot be deleted');
        END;

        CREATE TABLE IF NOT EXISTS ownership_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_name TEXT NOT NULL,
            timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            status TEXT NOT NULL DEFAULT 'Prepared',
            prepared_by TEXT NOT NULL,
            prepared_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            prepared_record TEXT NOT NULL DEFAULT '',
            ofac_verdict TEXT,
            holdings_json TEXT DEFAULT '[]'
        );

        CREATE TRIGGER IF NOT EXISTS trg_ownership_checks_no_update
        BEFORE UPDATE ON ownership_checks
        BEGIN
            SELECT RAISE(ABORT, 'append-only: ownership_checks cannot be updated');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_ownership_checks_no_delete
        BEFORE DELETE ON ownership_checks
        BEGIN
            SELECT RAISE(ABORT, 'append-only: ownership_checks cannot be deleted');
        END;

        CREATE TABLE IF NOT EXISTS ownership_parties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            check_id INTEGER NOT NULL,
            party_name TEXT NOT NULL,
            entity_type TEXT NOT NULL DEFAULT 'company',
            direct_pct REAL NOT NULL DEFAULT 0.0,
            effective_pct REAL NOT NULL DEFAULT 0.0,
            is_blocked INTEGER NOT NULL DEFAULT 0,
            blocked_source TEXT NOT NULL DEFAULT '',
            disposition TEXT NOT NULL DEFAULT 'Unresolved'
        );

        CREATE TRIGGER IF NOT EXISTS trg_ownership_parties_no_update
        BEFORE UPDATE ON ownership_parties
        BEGIN
            SELECT RAISE(ABORT, 'append-only: ownership_parties cannot be updated');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_ownership_parties_no_delete
        BEFORE DELETE ON ownership_parties
        BEGIN
            SELECT RAISE(ABORT, 'append-only: ownership_parties cannot be deleted');
        END;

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

        CREATE TABLE IF NOT EXISTS source_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            source_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            status TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '',
            record_count INTEGER NOT NULL DEFAULT 0,
            content_hash TEXT NOT NULL DEFAULT ''
        );

        CREATE TRIGGER IF NOT EXISTS trg_source_events_no_update
        BEFORE UPDATE ON source_events
        BEGIN
            SELECT RAISE(ABORT, 'append-only: source_events cannot be updated');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_source_events_no_delete
        BEFORE DELETE ON source_events
        BEGIN
            SELECT RAISE(ABORT, 'append-only: source_events cannot be deleted');
        END;

        CREATE TABLE IF NOT EXISTS manual_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            user_id TEXT NOT NULL,
            entity_name TEXT NOT NULL,
            source TEXT NOT NULL,
            result TEXT NOT NULL,
            comment TEXT NOT NULL DEFAULT '',
            report_file_name TEXT NOT NULL DEFAULT ''
        );

        CREATE TRIGGER IF NOT EXISTS trg_manual_checks_no_update
        BEFORE UPDATE ON manual_checks
        BEGIN
            SELECT RAISE(ABORT, 'append-only: manual_checks cannot be updated');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_manual_checks_no_delete
        BEFORE DELETE ON manual_checks
        BEGIN
            SELECT RAISE(ABORT, 'append-only: manual_checks cannot be deleted');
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
        DROP TRIGGER IF EXISTS trg_screening_hits_no_update;
        DROP TRIGGER IF EXISTS trg_screening_hits_no_delete;
        DROP TRIGGER IF EXISTS trg_ownership_checks_no_update;
        DROP TRIGGER IF EXISTS trg_ownership_checks_no_delete;
        DROP TRIGGER IF EXISTS trg_ownership_parties_no_update;
        DROP TRIGGER IF EXISTS trg_ownership_parties_no_delete;
        DROP TRIGGER IF EXISTS trg_ownership_audit_no_update;
        DROP TRIGGER IF EXISTS trg_ownership_audit_no_delete;
        DROP TRIGGER IF EXISTS trg_source_events_no_update;
        DROP TRIGGER IF EXISTS trg_source_events_no_delete;
        DROP TRIGGER IF EXISTS trg_manual_checks_no_update;
        DROP TRIGGER IF EXISTS trg_manual_checks_no_delete;
        DROP TABLE IF EXISTS records;
        DROP TABLE IF EXISTS batch_screening_log;
        DROP TABLE IF EXISTS manual_checks;
        DROP TABLE IF EXISTS source_events;
        DROP TABLE IF EXISTS ownership_audit_log;
        DROP TABLE IF EXISTS ownership_parties;
        DROP TABLE IF EXISTS ownership_checks;
        DROP TABLE IF EXISTS screening_hits;
        DROP TABLE IF EXISTS screening_log;
        """
    )


register_migration(1, up, down)
