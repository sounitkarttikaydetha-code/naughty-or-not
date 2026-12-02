"""SQLite repository adapter for Canary v2."""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import canary.adapters.storage.migrations.m001_initial_canary_schema  # noqa: F401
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
                INSERT INTO screening_log (user_id, auth_provider, inputs, result, score, duration_ms)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.get("user_id", "unknown"),
                    entry.get("auth_provider", "oidc"),
                    entry.get("inputs", ""),
                    entry.get("result", "NO_MATCH"),
                    float(entry.get("score", 0.0)),
                    int(entry.get("duration_ms", 0)),
                ),
            )
            return int(cur.lastrowid or 0)

    def create_ownership_check(self, target_name: str, preparer_id: str, holdings: List[Dict[str, Any]]) -> Dict[str, Any]:
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO ownership_checks (target_name, status, preparer_id, holdings_json)
                VALUES (?, 'DRAFT', ?, ?)
                """,
                (target_name, preparer_id, json.dumps(holdings)),
            )
            check_id = int(cur.lastrowid or 0)
        return self.get_ownership_check(check_id) or {"id": check_id, "target_name": target_name, "preparer_id": preparer_id, "status": "DRAFT"}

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
            "preparer_id": row["preparer_id"],
            "reviewer_id": row["reviewer_id"],
            "review_comment": row["review_comment"],
            "holdings": json.loads(row["holdings_json"] or "[]"),
        }

    def update_ownership_status(
        self,
        check_id: int,
        status: str,
        reviewer_id: Optional[str] = None,
        comment: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE ownership_checks
                SET status = ?, reviewer_id = COALESCE(?, reviewer_id), review_comment = COALESCE(?, review_comment)
                WHERE id = ?
                """,
                (status, reviewer_id, comment, check_id),
            )
        return self.get_ownership_check(check_id)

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
