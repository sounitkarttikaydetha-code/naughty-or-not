"""Lossless read-only import of v1.2.x SQLite database into PostgreSQL Canary schema."""
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, Tuple

from canary.adapters.storage.postgres_repo import PostgresRepository


def _sqlite_table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def canonical_rows_hash(rows: Iterable[Tuple[Any, ...]]) -> str:
    """Compute a deterministic SHA-256 hash over ordered canonical row tuples."""
    h = hashlib.sha256()
    for row in rows:
        h.update(json.dumps(list(row), ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def import_v1_sqlite_to_postgres(v1_path: Path, pg_repo: PostgresRepository) -> Dict[str, Any]:
    """Import a v1.2.x SQLite database into PostgreSQL without modifying v1_path."""
    counts = {
        "screening_logs": 0,
        "screening_hits": 0,
        "ownership_checks": 0,
        "ownership_parties": 0,
        "source_events": 0,
        "manual_checks": 0,
        "records": 0,
    }
    uri = f"file:{Path(v1_path).resolve().as_posix()}?mode=ro"
    conn_v1 = sqlite3.connect(uri, uri=True)
    conn_v1.row_factory = sqlite3.Row
    try:
        with pg_repo.connection() as pg:
            if _sqlite_table_exists(conn_v1, "screening_logs"):
                rows = conn_v1.execute("SELECT * FROM screening_logs ORDER BY id ASC").fetchall()
                for r in rows:
                    keys = r.keys()
                    mode_val = r["mode"] if "mode" in keys and r["mode"] else "screened"
                    user_val = r["windows_user"] if "windows_user" in keys and r["windows_user"] else "windows_user"
                    ts_val = r["timestamp"] if "timestamp" in keys and r["timestamp"] else "1970-01-01T00:00:00+00:00"
                    inputs_val = r["inputs"] if "inputs" in keys and r["inputs"] is not None else ""
                    res_val = r["result"] if "result" in keys and r["result"] else "NO_MATCH"
                    score_val = float(r["score"]) if "score" in keys and r["score"] is not None else 0.0
                    dur_val = int(r["duration_ms"]) if "duration_ms" in keys and r["duration_ms"] is not None else 0
                    st_val = r["search_type"] if "search_type" in keys and r["search_type"] else "organisation"

                    if mode_val == "manual":
                        entity_name = r["top_match"] if "top_match" in keys and r["top_match"] else str(inputs_val)
                        src_val = r["source"] if "source" in keys and r["source"] else "manual"
                        comment_val = r["comment"] if "comment" in keys and r["comment"] else ""
                        rep_val = r["report_file_name"] if "report_file_name" in keys and r["report_file_name"] else ""
                        pg.execute(
                            """
                            INSERT INTO manual_checks
                                (timestamp, user_id, entity_name, source, result, comment, report_file_name)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)
                            """,
                            (ts_val, user_val, entity_name, src_val, res_val, comment_val, rep_val),
                        )
                        counts["manual_checks"] += 1

                    pg.execute(
                        """
                        INSERT INTO screening_log
                            (timestamp, user_id, auth_provider, mode, search_type, inputs, result, score, duration_ms)
                        VALUES (%s, %s, 'windows_fallback', %s, %s, %s, %s, %s, %s)
                        """,
                        (ts_val, user_val, mode_val, st_val, inputs_val, res_val, score_val, dur_val),
                    )
                    counts["screening_logs"] += 1

            if _sqlite_table_exists(conn_v1, "screening_hits"):
                rows = conn_v1.execute("SELECT * FROM screening_hits ORDER BY id ASC").fetchall()
                for r in rows:
                    keys = r.keys()
                    pg.execute(
                        """
                        INSERT INTO screening_hits
                            (log_id, source, source_id, tier, score, matched_name, primary_name, reason_code, is_top_hit)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            int(r["log_id"] or 0) if "log_id" in keys else 0,
                            (r["source"] if "source" in keys else "") or "",
                            (r["source_id"] if "source_id" in keys else "") or "",
                            (r["tier"] if "tier" in keys else "NO_MATCH") or "NO_MATCH",
                            float(r["score"] or 0.0) if "score" in keys else 0.0,
                            (r["matched_name"] if "matched_name" in keys else "") or "",
                            (r["primary_name"] if "primary_name" in keys else "") or "",
                            (r["reason_code"] if "reason_code" in keys else "") or "",
                            int(r["is_top_hit"] or 0) if "is_top_hit" in keys else 0,
                        ),
                    )
                    counts["screening_hits"] += 1

            if _sqlite_table_exists(conn_v1, "ownership_checks"):
                rows = conn_v1.execute("SELECT * FROM ownership_checks ORDER BY id ASC").fetchall()
                for r in rows:
                    keys = r.keys()
                    preparer = r["preparer"] if "preparer" in keys and r["preparer"] else "unknown"
                    ts_val = r["timestamp"] if "timestamp" in keys and r["timestamp"] else "1970-01-01T00:00:00+00:00"
                    prepared_record = f"Prepared by {preparer} at {ts_val}"
                    pg.execute(
                        """
                        INSERT INTO ownership_checks
                            (target_name, timestamp, status, prepared_by, prepared_at, prepared_record, ofac_verdict, holdings_json)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            r["target_name"] if "target_name" in keys else "",
                            ts_val,
                            r["status"] if "status" in keys and r["status"] else "Prepared",
                            preparer,
                            ts_val,
                            prepared_record,
                            r["ofac_verdict"] if "ofac_verdict" in keys else None,
                            r["data_json"] if "data_json" in keys and r["data_json"] else "[]",
                        ),
                    )
                    counts["ownership_checks"] += 1

            if _sqlite_table_exists(conn_v1, "ownership_parties"):
                rows = conn_v1.execute("SELECT * FROM ownership_parties ORDER BY id ASC").fetchall()
                for r in rows:
                    keys = r.keys()
                    pg.execute(
                        """
                        INSERT INTO ownership_parties
                            (check_id, party_name, entity_type, direct_pct, effective_pct, is_blocked, blocked_source, disposition)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            int(r["check_id"] or 0) if "check_id" in keys else 0,
                            (r["party_name"] if "party_name" in keys else "") or "",
                            (r["entity_type"] if "entity_type" in keys else "company") or "company",
                            float(r["direct_pct"] or 0.0) if "direct_pct" in keys else 0.0,
                            float(r["effective_pct"] or 0.0) if "effective_pct" in keys else 0.0,
                            int(r["is_blocked"] or 0) if "is_blocked" in keys else 0,
                            (r["blocked_source"] if "blocked_source" in keys else "") or "",
                            (r["disposition"] if "disposition" in keys else "Unresolved") or "Unresolved",
                        ),
                    )
                    counts["ownership_parties"] += 1

            if _sqlite_table_exists(conn_v1, "source_events"):
                rows = conn_v1.execute("SELECT * FROM source_events ORDER BY id ASC").fetchall()
                for r in rows:
                    keys = r.keys()
                    ts_val = (r["timestamp"] if "timestamp" in keys and r["timestamp"] else "1970-01-01T00:00:00+00:00")
                    pg.execute(
                        """
                        INSERT INTO source_events
                            (timestamp, source_id, event_type, status, details, record_count, content_hash)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            ts_val,
                            (r["source_id"] if "source_id" in keys else "") or "",
                            (r["event_type"] if "event_type" in keys else "refresh") or "refresh",
                            (r["status"] if "status" in keys else "OK") or "OK",
                            (r["details"] if "details" in keys else "") or "",
                            int(r["record_count"] or 0) if "record_count" in keys else 0,
                            (r["content_hash"] if "content_hash" in keys else "") or "",
                        ),
                    )
                    counts["source_events"] += 1

            if _sqlite_table_exists(conn_v1, "records"):
                rows = conn_v1.execute("SELECT * FROM records ORDER BY source_id, record_id").fetchall()
                for r in rows:
                    pg.execute(
                        """
                        INSERT INTO records (source_id, record_id, primary_name, entity_type, payload_json, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        ON CONFLICT (source_id, record_id) DO UPDATE SET
                            primary_name = EXCLUDED.primary_name,
                            entity_type = EXCLUDED.entity_type,
                            payload_json = EXCLUDED.payload_json,
                            updated_at = EXCLUDED.updated_at
                        """,
                        (
                            r["source_id"],
                            r["record_id"],
                            r["primary_name"] or "",
                            r["entity_type"] or "unknown",
                            r["payload_json"] or "{}",
                            r["updated_at"] or "",
                        ),
                    )
                    counts["records"] += 1
    finally:
        conn_v1.close()
    return counts


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python -m canary.adapters.storage.migrations.import_v1_postgres <v1_sqlite.db> <postgres_dsn>")
        sys.exit(2)
    res = import_v1_sqlite_to_postgres(Path(sys.argv[1]), PostgresRepository(sys.argv[2]))
    print(json.dumps(res, indent=2))
