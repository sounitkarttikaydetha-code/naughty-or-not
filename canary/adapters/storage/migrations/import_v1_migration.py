"""Read-only import of v1.2.x SQLite database into Canary v2 schema."""
import sqlite3
from pathlib import Path
from typing import Dict


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def import_v1_database(v1_path: Path, conn_v2: sqlite3.Connection) -> Dict[str, int]:
    """Import v1 tables into v2 connection without modifying v1_path."""
    counts = {"screening_logs": 0, "ownership_checks": 0, "records": 0}
    uri = f"file:{Path(v1_path).resolve().as_posix()}?mode=ro"
    conn_v1 = sqlite3.connect(uri, uri=True)
    conn_v1.row_factory = sqlite3.Row
    try:
        if _table_exists(conn_v1, "screening_logs"):
            rows = conn_v1.execute("SELECT * FROM screening_logs").fetchall()
            for r in rows:
                keys = r.keys()
                user_val = r["windows_user"] if "windows_user" in keys and r["windows_user"] else "windows_user"
                ts_val = r["timestamp"] if "timestamp" in keys and r["timestamp"] else ""
                inputs_val = r["inputs"] if "inputs" in keys and r["inputs"] is not None else ""
                res_val = r["result"] if "result" in keys and r["result"] else "NO_MATCH"
                score_val = float(r["score"]) if "score" in keys and r["score"] is not None else 0.0
                dur_val = int(r["duration_ms"]) if "duration_ms" in keys and r["duration_ms"] is not None else 0
                if "id" in keys and r["id"] is not None:
                    conn_v2.execute(
                        """
                        INSERT OR IGNORE INTO screening_log
                        (id, timestamp, user_id, auth_provider, inputs, result, score, duration_ms)
                        VALUES (?, ?, ?, 'windows_fallback', ?, ?, ?, ?)
                        """,
                        (r["id"], ts_val, user_val, inputs_val, res_val, score_val, dur_val),
                    )
                else:
                    conn_v2.execute(
                        """
                        INSERT INTO screening_log
                        (timestamp, user_id, auth_provider, inputs, result, score, duration_ms)
                        VALUES (?, ?, 'windows_fallback', ?, ?, ?, ?)
                        """,
                        (ts_val, user_val, inputs_val, res_val, score_val, dur_val),
                    )
                counts["screening_logs"] += 1

        if _table_exists(conn_v1, "ownership_checks"):
            rows = conn_v1.execute("SELECT * FROM ownership_checks").fetchall()
            for r in rows:
                keys = r.keys()
                conn_v2.execute(
                    """
                    INSERT INTO ownership_checks
                    (target_name, timestamp, status, preparer_id, reviewer_id, ofac_verdict, holdings_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r["target_name"] if "target_name" in keys else "",
                        r["timestamp"] if "timestamp" in keys and r["timestamp"] else "",
                        r["status"] if "status" in keys and r["status"] else "DRAFT",
                        r["preparer"] if "preparer" in keys and r["preparer"] else "unknown",
                        r["reviewer"] if "reviewer" in keys else None,
                        r["ofac_verdict"] if "ofac_verdict" in keys else None,
                        r["data_json"] if "data_json" in keys and r["data_json"] else "[]",
                    ),
                )
                counts["ownership_checks"] += 1

        if _table_exists(conn_v1, "records"):
            rows = conn_v1.execute("SELECT * FROM records").fetchall()
            for r in rows:
                conn_v2.execute(
                    """
                    INSERT OR REPLACE INTO records
                    (source_id, record_id, primary_name, entity_type, payload_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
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

        conn_v2.commit()
    finally:
        conn_v1.close()
    return counts
