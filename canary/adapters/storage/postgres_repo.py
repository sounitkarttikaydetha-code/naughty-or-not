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

    def save_counterparty(
        self,
        name: str,
        owner: str,
        review_date: str,
        query_type: str = "organisation",
        identifiers: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        idents = list(identifiers or [])
        with self.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO saved_counterparties (name, query_type, identifiers_json, owner, review_date)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING *
                """,
                (name, query_type, json.dumps(idents), owner, review_date),
            ).fetchone()
        ca = row["created_at"]
        return {
            "id": row["id"],
            "name": row["name"],
            "query_type": row["query_type"],
            "identifiers": json.loads(row["identifiers_json"] or "[]"),
            "owner": row["owner"],
            "review_date": row["review_date"],
            "last_tier": row["last_tier"],
            "last_record_id": row["last_record_id"],
            "last_score": float(row["last_score"]),
            "created_at": ca.isoformat() if hasattr(ca, "isoformat") else str(ca),
        }

    def list_counterparties(self) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM saved_counterparties ORDER BY id ASC").fetchall()
        out = []
        for r in rows:
            ca = r["created_at"]
            out.append({
                "id": r["id"],
                "name": r["name"],
                "query_type": r["query_type"],
                "identifiers": json.loads(r["identifiers_json"] or "[]"),
                "owner": r["owner"],
                "review_date": r["review_date"],
                "last_tier": r["last_tier"],
                "last_record_id": r["last_record_id"],
                "last_score": float(r["last_score"]),
                "created_at": ca.isoformat() if hasattr(ca, "isoformat") else str(ca),
            })
        return out

    def update_counterparty_baseline(
        self,
        counterparty_id: int,
        last_tier: str,
        last_record_id: str,
        last_score: float,
    ) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE saved_counterparties
                SET last_tier = %s, last_record_id = %s, last_score = %s
                WHERE id = %s
                """,
                (last_tier, last_record_id, float(last_score), counterparty_id),
            )

    def create_alert_if_new(self, alert: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO monitoring_alerts
                    (counterparty_id, counterparty_name, source_id, list_change_id, record_id,
                     previous_tier, new_tier, score, dedup_key, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'OPEN')
                ON CONFLICT (dedup_key) DO NOTHING
                RETURNING *
                """,
                (
                    int(alert["counterparty_id"]),
                    alert["counterparty_name"],
                    alert["source_id"],
                    alert["list_change_id"],
                    alert["record_id"],
                    alert["previous_tier"],
                    alert["new_tier"],
                    float(alert.get("score") or 0.0),
                    alert["dedup_key"],
                ),
            ).fetchone()
        if not row:
            return None
        out = dict(row)
        if hasattr(out.get("created_at"), "isoformat"):
            out["created_at"] = out["created_at"].isoformat()
        out["owner"] = alert.get("owner", "")
        return out

    def list_alerts(self, status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM monitoring_alerts WHERE status = %s ORDER BY id DESC LIMIT %s",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM monitoring_alerts ORDER BY id DESC LIMIT %s",
                    (limit,),
                ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            if hasattr(item.get("created_at"), "isoformat"):
                item["created_at"] = item["created_at"].isoformat()
            out.append(item)
        return out

    def append_batch_upload_log(
        self,
        batch_id: str,
        user_id: str,
        filename: str,
        file_sha256: str,
        row_count: int,
    ) -> int:
        with self.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO batch_upload_log (batch_id, user_id, filename, file_sha256, row_count)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (batch_id, user_id, filename, file_sha256, int(row_count)),
            ).fetchone()
            return int(row["id"]) if row else 0

    def list_batch_upload_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM batch_upload_log ORDER BY id DESC LIMIT %s", (limit,)).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            if hasattr(item.get("timestamp"), "isoformat"):
                item["timestamp"] = item["timestamp"].isoformat()
            out.append(item)
        return out

    # --- Light Case Handling (Append-Only) ---

    @staticmethod
    def _norm_row(row: Any) -> Dict[str, Any]:
        item = dict(row)
        for key in ("created_at", "timestamp", "uploaded_at", "updated_at"):
            val = item.get(key)
            if hasattr(val, "isoformat"):
                item[key] = val.isoformat()
        return item

    def get_alert(self, alert_id: int) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM monitoring_alerts WHERE id = %s", (int(alert_id),)).fetchone()
        return self._norm_row(row) if row else None

    def _hydrate_case(self, conn: Any, row: Any) -> Dict[str, Any]:
        case_dict = self._norm_row(row)
        history_rows = conn.execute(
            "SELECT * FROM case_history WHERE case_id = %s ORDER BY id ASC",
            (case_dict["case_id"],),
        ).fetchall()
        att_rows = conn.execute(
            "SELECT * FROM case_attachments WHERE case_id = %s ORDER BY id ASC",
            (case_dict["case_id"],),
        ).fetchall()
        history = [self._norm_row(h) for h in history_rows]
        attachments = [self._norm_row(a) for a in att_rows]

        current_disposition = ""
        current_reason = ""
        last_actor = case_dict["opened_by"]
        updated_at = case_dict["created_at"]
        for h in history:
            if h.get("disposition"):
                current_disposition = h["disposition"]
                current_reason = h.get("reason", "")
            last_actor = h.get("actor_id") or last_actor
            updated_at = h.get("timestamp") or updated_at

        case_dict["history"] = history
        case_dict["attachments"] = attachments
        case_dict["status"] = current_disposition if current_disposition else "OPEN"
        case_dict["current_disposition"] = current_disposition or None
        case_dict["current_reason"] = current_reason or None
        case_dict["last_actor"] = last_actor
        case_dict["updated_at"] = updated_at
        return case_dict

    def create_case(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO cases
                    (case_id, opened_by, origin_type, alert_id, screening_log_id,
                     subject_name, source_id, record_id, hit_tier, score, notes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    entry["case_id"],
                    entry["opened_by"],
                    entry["origin_type"],
                    entry.get("alert_id"),
                    entry.get("screening_log_id"),
                    entry["subject_name"],
                    entry.get("source_id", ""),
                    entry.get("record_id", ""),
                    entry["hit_tier"],
                    float(entry.get("score") or 0.0),
                    entry.get("notes", ""),
                ),
            )
            conn.execute(
                """
                INSERT INTO case_history
                    (case_id, actor_id, event_type, disposition, reason, details_json)
                VALUES (%s, %s, 'OPENED', '', %s, %s)
                """,
                (
                    entry["case_id"],
                    entry["opened_by"],
                    entry.get("reason", "Case opened"),
                    json.dumps(
                        {
                            "origin_type": entry["origin_type"],
                            "alert_id": entry.get("alert_id"),
                            "source_id": entry.get("source_id", ""),
                            "record_id": entry.get("record_id", ""),
                            "hit_tier": entry["hit_tier"],
                        },
                        ensure_ascii=False,
                    ),
                ),
            )
            row = conn.execute("SELECT * FROM cases WHERE case_id = %s", (entry["case_id"],)).fetchone()
            return self._hydrate_case(conn, row)

    def get_case(self, case_id: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM cases WHERE case_id = %s", (case_id,)).fetchone()
            if not row:
                return None
            return self._hydrate_case(conn, row)

    def list_cases(self, status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM cases ORDER BY id DESC LIMIT %s", (int(limit),)).fetchall()
            out = [self._hydrate_case(conn, r) for r in rows]
        if status:
            target = status.strip().lower()
            out = [c for c in out if (c.get("status") or "").lower() == target]
        return out

    def append_case_history(
        self,
        case_id: str,
        actor_id: str,
        event_type: str,
        disposition: str,
        reason: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO case_history
                    (case_id, actor_id, event_type, disposition, reason, details_json)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    case_id,
                    actor_id,
                    event_type,
                    disposition,
                    reason,
                    json.dumps(details or {}, ensure_ascii=False),
                ),
            ).fetchone()
        return self._norm_row(row)

    def add_case_attachment(
        self,
        case_id: str,
        attachment_id: str,
        uploaded_by: str,
        filename: str,
        content_type: str,
        size_bytes: int,
        sha256: str,
        storage_path: str = "",
        note: str = "",
    ) -> Dict[str, Any]:
        with self.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO case_attachments
                    (case_id, attachment_id, uploaded_by, filename, content_type, size_bytes, sha256, storage_path, note)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    case_id,
                    attachment_id,
                    uploaded_by,
                    filename,
                    content_type,
                    int(size_bytes),
                    sha256,
                    storage_path,
                    note,
                ),
            ).fetchone()
            conn.execute(
                """
                INSERT INTO case_history
                    (case_id, actor_id, event_type, disposition, reason, details_json)
                VALUES (%s, %s, 'ATTACHMENT_ADDED', '', %s, %s)
                """,
                (
                    case_id,
                    uploaded_by,
                    note.strip() or f"Attachment added: {filename}",
                    json.dumps(
                        {"attachment_id": attachment_id, "filename": filename, "sha256": sha256, "size_bytes": int(size_bytes)},
                        ensure_ascii=False,
                    ),
                ),
            )
        return self._norm_row(row)

    # --- SAP / Ariba Integration Store ---

    def get_integration_idempotency(self, idempotency_key: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM integration_idempotency WHERE idempotency_key = %s",
                (idempotency_key,),
            ).fetchone()
        return self._norm_row(row) if row else None

    def save_integration_idempotency(
        self,
        idempotency_key: str,
        source_system: str,
        event_type: str,
        vendor_id: str,
        payload_sha256: str,
        response: Dict[str, Any],
    ) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO integration_idempotency
                    (idempotency_key, source_system, event_type, vendor_id, payload_sha256, response_json)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (idempotency_key) DO NOTHING
                """,
                (
                    idempotency_key,
                    source_system,
                    event_type,
                    vendor_id,
                    payload_sha256,
                    json.dumps(response, ensure_ascii=False),
                ),
            )

    def upsert_vendor_status(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        with self.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO integration_vendor_status
                    (vendor_id, vendor_name, source_system, last_event_id, last_event_type,
                     screening_status, hit_tier, case_reference, reason, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
                ON CONFLICT (vendor_id) DO UPDATE SET
                    vendor_name = EXCLUDED.vendor_name,
                    source_system = EXCLUDED.source_system,
                    last_event_id = EXCLUDED.last_event_id,
                    last_event_type = EXCLUDED.last_event_type,
                    screening_status = EXCLUDED.screening_status,
                    hit_tier = EXCLUDED.hit_tier,
                    case_reference = EXCLUDED.case_reference,
                    reason = EXCLUDED.reason,
                    updated_at = CURRENT_TIMESTAMP
                RETURNING *
                """,
                (
                    entry["vendor_id"],
                    entry["vendor_name"],
                    entry["source_system"],
                    entry.get("last_event_id", ""),
                    entry.get("last_event_type", ""),
                    entry["screening_status"],
                    entry.get("hit_tier", "NO_MATCH"),
                    entry.get("case_reference"),
                    entry.get("reason", ""),
                ),
            ).fetchone()
        return self._norm_row(row)

    def get_vendor_status(self, vendor_id: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM integration_vendor_status WHERE vendor_id = %s",
                (vendor_id,),
            ).fetchone()
        return self._norm_row(row) if row else None

    def list_vendor_statuses(self, limit: int = 500) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM integration_vendor_status ORDER BY id DESC LIMIT %s",
                (int(limit),),
            ).fetchall()
        return [self._norm_row(r) for r in rows]

    def create_dlq_entry(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        with self.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO integration_dlq
                    (dlq_id, source_system, event_id, idempotency_key, vendor_id,
                     event_type, payload_json, attempts, last_error, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'DEAD_LETTER')
                RETURNING *
                """,
                (
                    entry["dlq_id"],
                    entry["source_system"],
                    entry["event_id"],
                    entry["idempotency_key"],
                    entry["vendor_id"],
                    entry["event_type"],
                    json.dumps(entry["payload"], ensure_ascii=False),
                    int(entry.get("attempts") or 0),
                    entry.get("last_error", ""),
                ),
            ).fetchone()
        return self._norm_row(row)

    def get_dlq_entry(self, dlq_id: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM integration_dlq WHERE dlq_id = %s", (dlq_id,)).fetchone()
        return self._norm_row(row) if row else None

    def list_dlq_entries(self, status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM integration_dlq WHERE status = %s ORDER BY id DESC LIMIT %s",
                    (status, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM integration_dlq ORDER BY id DESC LIMIT %s",
                    (int(limit),),
                ).fetchall()
        return [self._norm_row(r) for r in rows]

    def mark_dlq_replayed(self, dlq_id: str, replayed_at: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                "UPDATE integration_dlq SET status = 'REPLAYED', replayed_at = %s WHERE dlq_id = %s RETURNING *",
                (replayed_at, dlq_id),
            ).fetchone()
        return self._norm_row(row) if row else None

    def append_integration_event_log(self, entry: Dict[str, Any]) -> int:
        with self.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO integration_events_log
                    (source_system, event_id, idempotency_key, vendor_id, event_type,
                     delivery_status, attempts, case_reference, details_json)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    entry["source_system"],
                    entry["event_id"],
                    entry["idempotency_key"],
                    entry["vendor_id"],
                    entry["event_type"],
                    entry["delivery_status"],
                    int(entry.get("attempts") or 1),
                    entry.get("case_reference"),
                    json.dumps(entry.get("details") or {}, ensure_ascii=False),
                ),
            ).fetchone()
        return int(row["id"]) if row else 0

    def list_integration_event_logs(self, source_system: Optional[str] = None, limit: int = 500) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            if source_system:
                rows = conn.execute(
                    "SELECT * FROM integration_events_log WHERE source_system = %s ORDER BY id DESC LIMIT %s",
                    (source_system, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM integration_events_log ORDER BY id DESC LIMIT %s",
                    (int(limit),),
                ).fetchall()
        return [self._norm_row(r) for r in rows]
