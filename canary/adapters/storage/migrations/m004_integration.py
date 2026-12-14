"""Migration 004: SAP/Ariba Group middleware integration tables."""
import sqlite3
from canary.adapters.storage.migrations.runner import register_migration


def up(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS integration_idempotency (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            idempotency_key TEXT NOT NULL UNIQUE,
            source_system TEXT NOT NULL,
            event_type TEXT NOT NULL,
            vendor_id TEXT NOT NULL,
            payload_sha256 TEXT NOT NULL,
            response_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS integration_vendor_status (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vendor_id TEXT NOT NULL UNIQUE,
            vendor_name TEXT NOT NULL,
            source_system TEXT NOT NULL,
            last_event_id TEXT NOT NULL DEFAULT '',
            last_event_type TEXT NOT NULL DEFAULT '',
            screening_status TEXT NOT NULL DEFAULT 'pending',
            hit_tier TEXT NOT NULL DEFAULT 'NO_MATCH',
            case_reference TEXT NULL,
            reason TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS integration_dlq (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dlq_id TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            source_system TEXT NOT NULL,
            event_id TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            vendor_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'DEAD_LETTER',
            replayed_at TEXT NULL
        );

        CREATE TABLE IF NOT EXISTS integration_events_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            source_system TEXT NOT NULL,
            event_id TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            vendor_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            delivery_status TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 1,
            case_reference TEXT NULL,
            details_json TEXT NOT NULL DEFAULT '{}'
        );

        CREATE TRIGGER IF NOT EXISTS trg_integration_events_log_no_update
        BEFORE UPDATE ON integration_events_log
        BEGIN
            SELECT RAISE(ABORT, 'append-only: integration_events_log cannot be updated');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_integration_events_log_no_delete
        BEFORE DELETE ON integration_events_log
        BEGIN
            SELECT RAISE(ABORT, 'append-only: integration_events_log cannot be deleted');
        END;
        """
    )


def down(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        DROP TRIGGER IF EXISTS trg_integration_events_log_no_update;
        DROP TRIGGER IF EXISTS trg_integration_events_log_no_delete;
        DROP TABLE IF EXISTS integration_events_log;
        DROP TABLE IF EXISTS integration_dlq;
        DROP TABLE IF EXISTS integration_vendor_status;
        DROP TABLE IF EXISTS integration_idempotency;
        """
    )


register_migration(4, up, down)
