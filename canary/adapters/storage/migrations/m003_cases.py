"""Migration 003: Append-only light case handling (cases, case_history, case_attachments)."""
import sqlite3
from canary.adapters.storage.migrations.runner import register_migration


def up(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS cases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            opened_by TEXT NOT NULL,
            origin_type TEXT NOT NULL,
            alert_id INTEGER NULL,
            screening_log_id INTEGER NULL,
            subject_name TEXT NOT NULL,
            source_id TEXT NOT NULL DEFAULT '',
            record_id TEXT NOT NULL DEFAULT '',
            hit_tier TEXT NOT NULL,
            score REAL NOT NULL DEFAULT 0.0,
            notes TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS case_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id TEXT NOT NULL,
            timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            actor_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            disposition TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL,
            details_json TEXT NOT NULL DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS case_attachments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id TEXT NOT NULL,
            attachment_id TEXT NOT NULL UNIQUE,
            uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            uploaded_by TEXT NOT NULL,
            filename TEXT NOT NULL,
            content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
            size_bytes INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT NOT NULL,
            storage_path TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT ''
        );

        CREATE INDEX IF NOT EXISTS idx_case_history_case_id ON case_history (case_id, id);
        CREATE INDEX IF NOT EXISTS idx_case_attachments_case_id ON case_attachments (case_id, id);

        CREATE TRIGGER IF NOT EXISTS trg_cases_no_update
        BEFORE UPDATE ON cases
        BEGIN
            SELECT RAISE(ABORT, 'append-only: cases cannot be updated');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_cases_no_delete
        BEFORE DELETE ON cases
        BEGIN
            SELECT RAISE(ABORT, 'append-only: cases cannot be deleted');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_case_history_no_update
        BEFORE UPDATE ON case_history
        BEGIN
            SELECT RAISE(ABORT, 'append-only: case_history cannot be updated');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_case_history_no_delete
        BEFORE DELETE ON case_history
        BEGIN
            SELECT RAISE(ABORT, 'append-only: case_history cannot be deleted');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_case_attachments_no_update
        BEFORE UPDATE ON case_attachments
        BEGIN
            SELECT RAISE(ABORT, 'append-only: case_attachments cannot be updated');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_case_attachments_no_delete
        BEFORE DELETE ON case_attachments
        BEGIN
            SELECT RAISE(ABORT, 'append-only: case_attachments cannot be deleted');
        END;
        """
    )


def down(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        DROP TRIGGER IF EXISTS trg_case_attachments_no_update;
        DROP TRIGGER IF EXISTS trg_case_attachments_no_delete;
        DROP TRIGGER IF EXISTS trg_case_history_no_update;
        DROP TRIGGER IF EXISTS trg_case_history_no_delete;
        DROP TRIGGER IF EXISTS trg_cases_no_update;
        DROP TRIGGER IF EXISTS trg_cases_no_delete;
        DROP INDEX IF EXISTS idx_case_attachments_case_id;
        DROP INDEX IF EXISTS idx_case_history_case_id;
        DROP TABLE IF EXISTS case_attachments;
        DROP TABLE IF EXISTS case_history;
        DROP TABLE IF EXISTS cases;
        """
    )


register_migration(3, up, down)
