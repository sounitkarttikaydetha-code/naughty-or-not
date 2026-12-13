"""PostgreSQL repository adapter for Canary v2 (append-only audit storage)."""
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import psycopg
from psycopg.rows import dict_row


class PostgresRepository:
    """Repository backed by PostgreSQL with exact parity to SQLiteRepository."""

    def __init__(self, dsn: str, run_migrations: bool = True):
        self.dsn = dsn.replace("postgresql+psycopg://", "postgresql://", 1)
        if run_migrations:
            self.run_migrations()

    def run_migrations(self) -> None:
        from alembic import command
        from alembic.config import Config

        project_root = Path(__file__).resolve().parent.parent.parent.parent
        alembic_ini = project_root / "alembic.ini"
        cfg = Config(str(alembic_ini))
        cfg.set_main_option("script_location", str(Path(__file__).resolve().parent / "alembic"))
        sa_url = self.dsn.replace("postgresql://", "postgresql+psycopg://", 1) if self.dsn.startswith("postgresql://") else self.dsn
        cfg.set_main_option("sqlalchemy.url", sa_url)
        command.upgrade(cfg, "head")

    @contextmanager
    def connection(self) -> Iterator[psycopg.Connection]:
        conn = psycopg.connect(self.dsn, row_factory=dict_row)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def append_screening_log(self, entry: Dict[str, Any]) -> int:
        with self.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO screening_log
                    (user_id, auth_provider, mode, search_type, inputs, result, score, duration_ms, list_dates_json)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    entry.get("user_id", "unknown"),
                    entry.get("auth_provider", "oidc"),
                    entry.get("mode", "screened"),
                    entry.get("search_type", "organisation"),
                    entry.get("inputs", ""),
                    entry.get("result", "NO_MATCH"),
                    float(entry.get("score", 0.0)),
                    int(entry.get("duration_ms", 0)),
                    json.dumps(entry.get("list_dates") or {}),
                ),
            ).fetchone()
            log_id = int(row["id"]) if row else 0
            for hit in entry.get("hits") or []:
                conn.execute(
                    """
                    INSERT INTO screening_hits
                        (log_id, source, source_id, tier, score, matched_name, primary_name, reason_code, is_top_hit)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        log_id,
                        hit.get("source", ""),
                        str(hit.get("source_id", "")),
                        hit.get("tier", "NO_MATCH"),
                        float(hit.get("score", 0.0)),
                        hit.get("matched_name", ""),
                        hit.get("primary_name", ""),
                        hit.get("reason", ""),
                        1 if hit.get("is_top_hit") else 0,
                    ),
                )
            return log_id

    def create_ownership_check(
        self,
        target_name: str,
        prepared_by: str,
        prepared_at: Optional[str] = None,
        holdings: Optional[List[Dict[str, Any]]] = None,
        ofac_verdict: Optional[str] = None,
    ) -> Dict[str, Any]:
        ts = prepared_at or datetime.now(timezone.utc).isoformat()
        prepared_record = f"Prepared by {prepared_by} at {ts}"
        holdings_list = holdings or []
        with self.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO ownership_checks
                    (target_name, timestamp, status, prepared_by, prepared_at, prepared_record, ofac_verdict, holdings_json)
                VALUES (%s, %s, 'Prepared', %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (target_name, ts, prepared_by, ts, prepared_record, ofac_verdict, json.dumps(holdings_list)),
            ).fetchone()
            check_id = int(row["id"]) if row else 0
            for h in holdings_list:
                conn.execute(
                    """
                    INSERT INTO ownership_parties
                        (check_id, party_name, entity_type, direct_pct, effective_pct, is_blocked, blocked_source, disposition)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        check_id,
                        h.get("shareholder_name") or h.get("party_name") or "",
                        h.get("entity_type") or "company",
                        float(h.get("share_pct") or h.get("direct_pct") or 0.0),
                        float(h.get("effective_pct") or h.get("share_pct") or 0.0),
                        1 if h.get("is_blocked") else 0,
                        h.get("blocked_source") or "",
                        h.get("disposition") or "Unresolved",
                    ),
                )
        return self.get_ownership_check(check_id) or {
            "id": check_id,
            "target_name": target_name,
            "prepared_by": prepared_by,
            "prepared_at": ts,
            "prepared_record": prepared_record,
            "status": "Prepared",
            "holdings": holdings_list,
        }

    def get_ownership_check(self, check_id: int) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM ownership_checks WHERE id = %s", (check_id,)).fetchone()
        if not row:
            return None
        ts = row["timestamp"]
        return {
            "id": row["id"],
            "target_name": row["target_name"],
            "timestamp": ts.isoformat() if hasattr(ts, "isoformat") else str(ts),
            "status": row["status"],
            "prepared_by": row["prepared_by"],
            "prepared_at": row["prepared_at"],
            "prepared_record": row["prepared_record"],
            "ofac_verdict": row["ofac_verdict"],
            "holdings": json.loads(row["holdings_json"] or "[]"),
        }

    def append_ownership_audit(
        self,
        check_id: int,
        actor_id: str,
        action: str,
        from_status: str,
        to_status: str,
        comment: str = "",
    ) -> int:
        with self.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO ownership_audit_log (check_id, actor_id, action, from_status, to_status, comment)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (check_id, actor_id, action, from_status, to_status, comment),
            ).fetchone()
            return int(row["id"]) if row else 0

    def append_source_event(
        self,
        source_id: str,
        event_type: str,
        status: str,
        details: str = "",
        record_count: int = 0,
        content_hash: str = "",
    ) -> int:
        with self.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO source_events (source_id, event_type, status, details, record_count, content_hash)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (source_id, event_type, status, details, int(record_count), content_hash),
            ).fetchone()
            return int(row["id"]) if row else 0

    def save_manual_check(
        self,
        user_id: str,
        entity_name: str,
        source: str,
        result: str,
        comment: str = "",
        report_file_name: str = "",
    ) -> Dict[str, Any]:
        ts = datetime.now(timezone.utc).isoformat()
        with self.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO manual_checks (timestamp, user_id, entity_name, source, result, comment, report_file_name)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (ts, user_id, entity_name, source, result, comment, report_file_name),
            ).fetchone()
            row_id = int(row["id"]) if row else 0
        return {
            "id": row_id,
            "timestamp": ts,
            "user_id": user_id,
            "entity_name": entity_name,
            "source": source,
            "result": result,
            "comment": comment,
            "report_file_name": report_file_name,
        }

    def list_manual_checks(self, entity_name: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            if entity_name:
                rows = conn.execute(
                    """
                    SELECT * FROM manual_checks
                    WHERE LOWER(entity_name) = LOWER(%s)
                    ORDER BY id DESC LIMIT %s
                    """,
                    (entity_name.strip(), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM manual_checks ORDER BY id DESC LIMIT %s",
                    (limit,),
                ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            if hasattr(item.get("timestamp"), "isoformat"):
                item["timestamp"] = item["timestamp"].isoformat()
            out.append(item)
        return out

    def save_batch(self, batch_id: str, user_id: str, results: List[Dict[str, Any]]) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO batch_screening_log (batch_id, user_id, status, total_items, results_json)
                VALUES (%s, %s, 'COMPLETED', %s, %s)
                ON CONFLICT (batch_id) DO NOTHING
                """,
                (batch_id, user_id, len(results), json.dumps(results)),
            )

    def get_batch(self, batch_id: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM batch_screening_log WHERE batch_id = %s", (batch_id,)).fetchone()
        if not row:
            return None
        ca = row["created_at"]
        return {
            "batch_id": row["batch_id"],
            "created_at": ca.isoformat() if hasattr(ca, "isoformat") else str(ca),
            "user_id": row["user_id"],
            "status": row["status"],
            "total_items": row["total_items"],
            "results": json.loads(row["results_json"] or "[]"),
        }
