"""SQLite repository adapter for Canary v2."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import canary.adapters.storage.migrations.m001_initial_canary_schema  # noqa: F401
import canary.adapters.storage.migrations.m002_monitoring_and_batch  # noqa: F401
import canary.adapters.storage.migrations.m003_cases  # noqa: F401
import canary.adapters.storage.migrations.m004_integration  # noqa: F401
from canary.adapters.storage.migrations.runner import migrate_up


class SQLiteRepository:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            migrate_up(conn)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def append_screening_log(self, entry: Dict[str, Any]) -> int:
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO screening_log
                    (user_id, auth_provider, mode, search_type, inputs, result, score, duration_ms, list_dates_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            )
            log_id = int(cur.lastrowid or 0)
            for hit in entry.get("hits") or []:
                conn.execute(
                    """
                    INSERT INTO screening_hits
                        (log_id, source, source_id, tier, score, matched_name, primary_name, reason_code, is_top_hit)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            cur = conn.execute(
                """
                INSERT INTO ownership_checks
                    (target_name, timestamp, status, prepared_by, prepared_at, prepared_record, ofac_verdict, holdings_json)
                VALUES (?, ?, 'Prepared', ?, ?, ?, ?, ?)
                """,
                (target_name, ts, prepared_by, ts, prepared_record, ofac_verdict, json.dumps(holdings_list)),
            )
            check_id = int(cur.lastrowid or 0)
            for h in holdings_list:
                conn.execute(
                    """
                    INSERT INTO ownership_parties
                        (check_id, party_name, entity_type, direct_pct, effective_pct, is_blocked, blocked_source, disposition)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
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
            row = conn.execute("SELECT * FROM ownership_checks WHERE id = ?", (check_id,)).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "target_name": row["target_name"],
            "timestamp": row["timestamp"],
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
            cur = conn.execute(
                """
                INSERT INTO ownership_audit_log (check_id, actor_id, action, from_status, to_status, comment)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (check_id, actor_id, action, from_status, to_status, comment),
            )
            return int(cur.lastrowid or 0)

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
            cur = conn.execute(
                """
                INSERT INTO source_events (source_id, event_type, status, details, record_count, content_hash)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (source_id, event_type, status, details, int(record_count), content_hash),
            )
            return int(cur.lastrowid or 0)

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
            cur = conn.execute(
                """
                INSERT INTO manual_checks (timestamp, user_id, entity_name, source, result, comment, report_file_name)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, user_id, entity_name, source, result, comment, report_file_name),
            )
            row_id = int(cur.lastrowid or 0)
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
                    WHERE LOWER(entity_name) = LOWER(?)
                    ORDER BY id DESC LIMIT ?
                    """,
                    (entity_name.strip(), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM manual_checks ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def save_batch(self, batch_id: str, user_id: str, results: List[Dict[str, Any]]) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO batch_screening_log (batch_id, user_id, status, total_items, results_json)
                VALUES (?, ?, 'COMPLETED', ?, ?)
                """,
                (batch_id, user_id, len(results), json.dumps(results)),
            )

    def get_batch(self, batch_id: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM batch_screening_log WHERE batch_id = ?", (batch_id,)).fetchone()
        if not row:
            return None
        return {
            "batch_id": row["batch_id"],
            "created_at": row["created_at"],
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
            cur = conn.execute(
                """
                INSERT INTO saved_counterparties (name, query_type, identifiers_json, owner, review_date)
                VALUES (?, ?, ?, ?, ?)
                """,
                (name, query_type, json.dumps(idents), owner, review_date),
            )
            cid = int(cur.lastrowid or 0)
            row = conn.execute("SELECT * FROM saved_counterparties WHERE id = ?", (cid,)).fetchone()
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
            "created_at": row["created_at"],
        }

    def list_counterparties(self) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM saved_counterparties ORDER BY id ASC").fetchall()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "query_type": r["query_type"],
                "identifiers": json.loads(r["identifiers_json"] or "[]"),
                "owner": r["owner"],
                "review_date": r["review_date"],
                "last_tier": r["last_tier"],
                "last_record_id": r["last_record_id"],
                "last_score": float(r["last_score"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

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
                SET last_tier = ?, last_record_id = ?, last_score = ?
                WHERE id = ?
                """,
                (last_tier, last_record_id, float(last_score), counterparty_id),
            )

    def create_alert_if_new(self, alert: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO monitoring_alerts
                    (counterparty_id, counterparty_name, source_id, list_change_id, record_id,
                     previous_tier, new_tier, score, dedup_key, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN')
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
            )
            if cur.rowcount == 0:
                return None
            aid = int(cur.lastrowid or 0)
            row = conn.execute("SELECT * FROM monitoring_alerts WHERE id = ?", (aid,)).fetchone()
        out = dict(row)
        out["owner"] = alert.get("owner", "")
        return out

    def list_alerts(self, status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM monitoring_alerts WHERE status = ? ORDER BY id DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM monitoring_alerts ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def append_batch_upload_log(
        self,
        batch_id: str,
        user_id: str,
        filename: str,
        file_sha256: str,
        row_count: int,
    ) -> int:
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO batch_upload_log (batch_id, user_id, filename, file_sha256, row_count)
                VALUES (?, ?, ?, ?, ?)
                """,
                (batch_id, user_id, filename, file_sha256, int(row_count)),
            )
            return int(cur.lastrowid or 0)

    def list_batch_upload_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM batch_upload_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # --- Light Case Handling (Append-Only) ---

    def get_alert(self, alert_id: int) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM monitoring_alerts WHERE id = ?", (int(alert_id),)).fetchone()
        return dict(row) if row else None

    def _hydrate_case(self, conn: sqlite3.Connection, row: sqlite3.Row) -> Dict[str, Any]:
        case_dict = dict(row)
        history_rows = conn.execute(
            "SELECT * FROM case_history WHERE case_id = ? ORDER BY id ASC",
            (case_dict["case_id"],),
        ).fetchall()
        att_rows = conn.execute(
            "SELECT * FROM case_attachments WHERE case_id = ? ORDER BY id ASC",
            (case_dict["case_id"],),
        ).fetchall()
        history = [dict(h) for h in history_rows]
        attachments = [dict(a) for a in att_rows]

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
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                VALUES (?, ?, 'OPENED', '', ?, ?)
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
            row = conn.execute("SELECT * FROM cases WHERE case_id = ?", (entry["case_id"],)).fetchone()
            return self._hydrate_case(conn, row)

    def get_case(self, case_id: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
            if not row:
                return None
            return self._hydrate_case(conn, row)

    def list_cases(self, status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM cases ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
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
            cur = conn.execute(
                """
                INSERT INTO case_history
                    (case_id, actor_id, event_type, disposition, reason, details_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    case_id,
                    actor_id,
                    event_type,
                    disposition,
                    reason,
                    json.dumps(details or {}, ensure_ascii=False),
                ),
            )
            hid = int(cur.lastrowid or 0)
            row = conn.execute("SELECT * FROM case_history WHERE id = ?", (hid,)).fetchone()
        return dict(row)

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
            cur = conn.execute(
                """
                INSERT INTO case_attachments
                    (case_id, attachment_id, uploaded_by, filename, content_type, size_bytes, sha256, storage_path, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            )
            aid = int(cur.lastrowid or 0)
            conn.execute(
                """
                INSERT INTO case_history
                    (case_id, actor_id, event_type, disposition, reason, details_json)
                VALUES (?, ?, 'ATTACHMENT_ADDED', '', ?, ?)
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
            row = conn.execute("SELECT * FROM case_attachments WHERE id = ?", (aid,)).fetchone()
        return dict(row)

    # --- SAP / Ariba Integration Store ---

    def get_integration_idempotency(self, idempotency_key: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM integration_idempotency WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return dict(row) if row else None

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
                INSERT OR IGNORE INTO integration_idempotency
                    (idempotency_key, source_system, event_type, vendor_id, payload_sha256, response_json)
                VALUES (?, ?, ?, ?, ?, ?)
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
            conn.execute(
                """
                INSERT INTO integration_vendor_status
                    (vendor_id, vendor_name, source_system, last_event_id, last_event_type,
                     screening_status, hit_tier, case_reference, reason, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(vendor_id) DO UPDATE SET
                    vendor_name = excluded.vendor_name,
                    source_system = excluded.source_system,
                    last_event_id = excluded.last_event_id,
                    last_event_type = excluded.last_event_type,
                    screening_status = excluded.screening_status,
                    hit_tier = excluded.hit_tier,
                    case_reference = excluded.case_reference,
                    reason = excluded.reason,
                    updated_at = CURRENT_TIMESTAMP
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
            )
            row = conn.execute(
                "SELECT * FROM integration_vendor_status WHERE vendor_id = ?",
                (entry["vendor_id"],),
            ).fetchone()
        return dict(row)

    def get_vendor_status(self, vendor_id: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM integration_vendor_status WHERE vendor_id = ?",
                (vendor_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_vendor_statuses(self, limit: int = 500) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM integration_vendor_status ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(r) for r in rows]

    def create_dlq_entry(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO integration_dlq
                    (dlq_id, source_system, event_id, idempotency_key, vendor_id,
                     event_type, payload_json, attempts, last_error, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'DEAD_LETTER')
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
            )
            row = conn.execute("SELECT * FROM integration_dlq WHERE dlq_id = ?", (entry["dlq_id"],)).fetchone()
        return dict(row)

    def get_dlq_entry(self, dlq_id: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM integration_dlq WHERE dlq_id = ?", (dlq_id,)).fetchone()
        return dict(row) if row else None

    def list_dlq_entries(self, status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM integration_dlq WHERE status = ? ORDER BY id DESC LIMIT ?",
                    (status, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM integration_dlq ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return [dict(r) for r in rows]

    def mark_dlq_replayed(self, dlq_id: str, replayed_at: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            conn.execute(
                "UPDATE integration_dlq SET status = 'REPLAYED', replayed_at = ? WHERE dlq_id = ?",
                (replayed_at, dlq_id),
            )
            row = conn.execute("SELECT * FROM integration_dlq WHERE dlq_id = ?", (dlq_id,)).fetchone()
        return dict(row) if row else None

    def append_integration_event_log(self, entry: Dict[str, Any]) -> int:
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO integration_events_log
                    (source_system, event_id, idempotency_key, vendor_id, event_type,
                     delivery_status, attempts, case_reference, details_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            )
            return int(cur.lastrowid or 0)

    def list_integration_event_logs(self, source_system: Optional[str] = None, limit: int = 500) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            if source_system:
                rows = conn.execute(
                    "SELECT * FROM integration_events_log WHERE source_system = ? ORDER BY id DESC LIMIT ?",
                    (source_system, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM integration_events_log ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return [dict(r) for r in rows]
