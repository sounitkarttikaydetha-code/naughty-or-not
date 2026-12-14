"""Migration 002: Monitoring counterparties, alerts, and append-only batch upload audit."""
import sqlite3
from canary.adapters.storage.migrations.runner import register_migration


def up(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS saved_counterparties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            query_type TEXT NOT NULL DEFAULT 'organisation',
            identifiers_json TEXT NOT NULL DEFAULT '[]',
            owner TEXT NOT NULL,
            review_date TEXT NOT NULL,
            last_tier TEXT NOT NULL DEFAULT 'NO_MATCH',
            last_record_id TEXT NOT NULL DEFAULT '',
            last_score REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS monitoring_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            counterparty_id INTEGER NOT NULL,
            counterparty_name TEXT NOT NULL,
            source_id TEXT NOT NULL,
            list_change_id TEXT NOT NULL,
            record_id TEXT NOT NULL,
            previous_tier TEXT NOT NULL,
            new_tier TEXT NOT NULL,
            score REAL NOT NULL DEFAULT 0.0,
            dedup_key TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'OPEN'
        );

        CREATE TABLE IF NOT EXISTS batch_upload_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT NOT NULL,
            timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            user_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            file_sha256 TEXT NOT NULL,
            row_count INTEGER NOT NULL DEFAULT 0
        );

        CREATE TRIGGER IF NOT EXISTS trg_batch_upload_log_no_update
        BEFORE UPDATE ON batch_upload_log
        BEGIN
            SELECT RAISE(ABORT, 'append-only: batch_upload_log cannot be updated');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_batch_upload_log_no_delete
        BEFORE DELETE ON batch_upload_log
        BEGIN
            SELECT RAISE(ABORT, 'append-only: batch_upload_log cannot be deleted');
        END;
        """
    )


def down(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        DROP TRIGGER IF EXISTS trg_batch_upload_log_no_update;
        DROP TRIGGER IF EXISTS trg_batch_upload_log_no_delete;
        DROP TABLE IF EXISTS batch_upload_log;
        DROP TABLE IF EXISTS monitoring_alerts;
        DROP TABLE IF EXISTS saved_counterparties;
        """
    )


register_migration(2, up, down)
