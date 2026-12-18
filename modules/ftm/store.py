"""SQLite-backed FollowTheMoney statement store, resolver decisions, and Clearance metadata."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from followthemoney import model as ftm_model
from followthemoney.dataset import Dataset
from followthemoney.proxy import EntityProxy
from followthemoney.statement import Statement, StatementEntity

from modules.common.paths import get_cache_dir


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def deterministic_entity_id(dataset: str, source_id: str, prefix: str = "cc") -> str:
    """Return a stable deterministic FtM entity ID for a source record."""
    ds = (dataset or "unknown").strip().lower()
    sid = (source_id or "").strip()
    digest = hashlib.sha1(f"{ds}:{sid}".encode("utf-8")).hexdigest()[:24]
    return f"{prefix}-{ds}-{digest}"


@dataclass(frozen=True)
class StatementRecord:
    entity_id: str
    canonical_id: str
    schema: str
    prop: str
    value: str
    dataset: str
    first_seen: str
    last_seen: str
    statement_id: str = ""
    prop_type: str = ""
    lang: Optional[str] = None
    original_value: Optional[str] = None
    external: bool = False
    origin: Optional[str] = None


class StatementStore:
    """Stores FtM statements with provenance, merge decisions, and Clearance-specific metadata."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else (get_cache_dir() / "ftm_statements.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS ftm_statements (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    statement_id TEXT,
                    entity_id TEXT NOT NULL,
                    canonical_id TEXT NOT NULL,
                    schema TEXT NOT NULL,
                    prop TEXT NOT NULL,
                    prop_type TEXT,
                    value TEXT NOT NULL,
                    dataset TEXT NOT NULL,
                    lang TEXT,
                    original_value TEXT,
                    first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL,
                    external INTEGER NOT NULL DEFAULT 0,
                    origin TEXT,
                    UNIQUE(entity_id, prop, value, dataset)
                );
                CREATE INDEX IF NOT EXISTS idx_ftm_stmt_entity ON ftm_statements(entity_id);
                CREATE INDEX IF NOT EXISTS idx_ftm_stmt_canon ON ftm_statements(canonical_id);
                CREATE INDEX IF NOT EXISTS idx_ftm_stmt_ds ON ftm_statements(dataset);
                CREATE INDEX IF NOT EXISTS idx_ftm_stmt_spv ON ftm_statements(schema, prop, value);

                CREATE TABLE IF NOT EXISTS ftm_datasets (
                    name TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    summary TEXT,
                    url TEXT,
                    updated_at TEXT NOT NULL,
                    metadata_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ftm_resolver_decisions (
                    canonical_id TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    rule_name TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(canonical_id, entity_id)
                );

                CREATE TABLE IF NOT EXISTS ftm_clearance_meta (
                    entity_id TEXT NOT NULL,
                    meta_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(entity_id, meta_type)
                );
                """
            )
            # Migrate 3.5.9 ftm_statements table in-place if upgrading an existing DB
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(ftm_statements)").fetchall()}
            for col_name, col_def in (
                ("statement_id", "TEXT"),
                ("prop_type", "TEXT"),
                ("lang", "TEXT"),
                ("original_value", "TEXT"),
                ("external", "INTEGER NOT NULL DEFAULT 0"),
                ("origin", "TEXT"),
            ):
                if col_name not in cols:
                    conn.execute(f"ALTER TABLE ftm_statements ADD COLUMN {col_name} {col_def}")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_ftm_stmt_id ON ftm_statements(statement_id)")

    def upsert_entities(
        self,
        proxies: Sequence[EntityProxy],
        dataset: str,
        seen_at: Optional[str] = None,
        canonical_map: Optional[Dict[str, str]] = None,
        replace_dataset: bool = False,
    ) -> int:
        """Persist FtM EntityProxy objects as statement rows; returns statement count written."""
        ts = seen_at or _utc_now_iso()
        ds = (dataset or "unknown").strip()
        cmap = canonical_map or {}
        rows: List[Tuple[Any, ...]] = []
        for proxy in proxies:
            if not proxy.id:
                continue
            eid = str(proxy.id)
            cid = str(cmap.get(eid, eid))
            for st in Statement.from_entity(proxy, dataset=ds, first_seen=ts, last_seen=ts):
                if st.prop == "id" or not st.value:
                    continue
                stmt_id = Statement.make_key(ds, eid, st.prop, st.value, st.external)
                rows.append((
                    stmt_id,
                    eid,
                    cid,
                    st.schema,
                    st.prop,
                    st.prop_type,
                    st.value,
                    ds,
                    st.lang,
                    st.original_value,
                    ts,
                    ts,
                    1 if st.external else 0,
                    st.origin,
                ))

        if not rows and not replace_dataset:
            return 0

        self.register_dataset(ds)
        with self._connect() as conn:
            if replace_dataset:
                conn.execute("DELETE FROM ftm_statements WHERE dataset = ?", (ds,))
            conn.executemany(
                """
                INSERT INTO ftm_statements(
                    statement_id, entity_id, canonical_id, schema, prop, prop_type,
                    value, dataset, lang, original_value, first_seen, last_seen, external, origin
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(entity_id, prop, value, dataset) DO UPDATE SET
                    statement_id = excluded.statement_id,
                    canonical_id = excluded.canonical_id,
                    schema = excluded.schema,
                    prop_type = excluded.prop_type,
                    last_seen = excluded.last_seen
                """,
                rows,
            )
        return len(rows)

    def register_dataset(
        self,
        name: str,
        *,
        title: Optional[str] = None,
        summary: Optional[str] = None,
        url: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Persist FtM 4.x Dataset metadata in ftm_datasets."""
        ds_name = (name or "unknown").strip()
        ds_slug = re.sub(r"[^a-z0-9_]+", "_", ds_name.lower()).strip("_") or "unknown"
        ds_payload: Dict[str, Any] = {"name": ds_slug, "title": title or ds_name}
        if summary:
            ds_payload["summary"] = summary
        if url:
            ds_payload["url"] = url
        ds_obj = Dataset.make(ds_payload)
        meta = ds_obj.to_dict()
        ts = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO ftm_datasets(name, title, summary, url, updated_at, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    title = COALESCE(NULLIF(excluded.title, ''), ftm_datasets.title),
                    summary = COALESCE(NULLIF(excluded.summary, ''), ftm_datasets.summary),
                    url = COALESCE(NULLIF(excluded.url, ''), ftm_datasets.url),
                    updated_at = excluded.updated_at,
                    metadata_json = excluded.metadata_json
                """,
                (ds_name, title or ds_name, summary or "", url or "", ts, json.dumps(meta, ensure_ascii=False)),
            )
        return meta

    def get_datasets(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM ftm_datasets ORDER BY name").fetchall()
            return [
                {
                    "name": r["name"],
                    "title": r["title"],
                    "summary": r["summary"],
                    "url": r["url"],
                    "updated_at": r["updated_at"],
                    "metadata": json.loads(r["metadata_json"]),
                }
                for r in rows
            ]

    def get_statements(
        self,
        *,
        entity_id: Optional[str] = None,
        canonical_id: Optional[str] = None,
        dataset: Optional[str] = None,
    ) -> List[StatementRecord]:
        clauses: List[str] = []
        params: List[Any] = []
        if entity_id:
            clauses.append("entity_id = ?")
            params.append(entity_id)
        if canonical_id:
            clauses.append("canonical_id = ?")
            params.append(canonical_id)
        if dataset:
            clauses.append("dataset = ?")
            params.append(dataset)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            cur = conn.execute(
                f"""
                SELECT statement_id, entity_id, canonical_id, schema, prop, prop_type,
                       value, dataset, lang, original_value, first_seen, last_seen, external, origin
                FROM ftm_statements {where}
                """,
                params,
            )
            return [
                StatementRecord(
                    entity_id=r["entity_id"],
                    canonical_id=r["canonical_id"],
                    schema=r["schema"],
                    prop=r["prop"],
                    value=r["value"],
                    dataset=r["dataset"],
                    first_seen=r["first_seen"],
                    last_seen=r["last_seen"],
                    statement_id=r["statement_id"] or "",
                    prop_type=r["prop_type"] or "",
                    lang=r["lang"],
                    original_value=r["original_value"],
                    external=bool(r["external"]),
                    origin=r["origin"],
                )
                for r in cur.fetchall()
            ]

    def build_proxy(self, entity_id: str, *, by_canonical: bool = False) -> Optional[EntityProxy]:
        stmts = self.get_statements(canonical_id=entity_id) if by_canonical else self.get_statements(entity_id=entity_id)
        if not stmts:
            return None
        schema_names = {s.schema for s in stmts}
        # Pick most specific schema if multiple merged
        chosen_schema = sorted(
            schema_names,
            key=lambda s: len(ftm_model.get(s).names) if ftm_model.get(s) else 0,
            reverse=True,
        )[0]
        proxy = ftm_model.make_entity(chosen_schema)
        proxy.id = entity_id
        for s in stmts:
            if s.prop in proxy.schema.properties:
                proxy.add(s.prop, s.value, quiet=True)
        return proxy

    def record_resolver_decision(
        self,
        canonical_id: str,
        entity_id: str,
        decision: str,
        rule_name: str,
        evidence: Dict[str, Any],
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO ftm_resolver_decisions(canonical_id, entity_id, decision, rule_name, evidence_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_id, entity_id) DO UPDATE SET
                    decision = excluded.decision,
                    rule_name = excluded.rule_name,
                    evidence_json = excluded.evidence_json,
                    created_at = excluded.created_at
                """,
                (canonical_id, entity_id, decision, rule_name, json.dumps(evidence, ensure_ascii=False), _utc_now_iso()),
            )

    def get_resolver_decisions(self, canonical_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if canonical_id:
                rows = conn.execute(
                    "SELECT * FROM ftm_resolver_decisions WHERE canonical_id = ? ORDER BY entity_id",
                    (canonical_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM ftm_resolver_decisions ORDER BY canonical_id, entity_id").fetchall()
            return [
                {
                    "canonical_id": r["canonical_id"],
                    "entity_id": r["entity_id"],
                    "decision": r["decision"],
                    "rule_name": r["rule_name"],
                    "evidence": json.loads(r["evidence_json"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def set_clearance_meta(self, entity_id: str, meta_type: str, payload: Dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO ftm_clearance_meta(entity_id, meta_type, payload_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(entity_id, meta_type) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (entity_id, meta_type, json.dumps(payload, ensure_ascii=False), _utc_now_iso()),
            )

    def get_clearance_meta(self, entity_id: str, meta_type: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if meta_type:
                rows = conn.execute(
                    "SELECT * FROM ftm_clearance_meta WHERE entity_id = ? AND meta_type = ?",
                    (entity_id, meta_type),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM ftm_clearance_meta WHERE entity_id = ?", (entity_id,)).fetchall()
            return [
                {
                    "entity_id": r["entity_id"],
                    "meta_type": r["meta_type"],
                    "payload": json.loads(r["payload_json"]),
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ]

    def get_listing_history(self, entity_id: str, last_screened_at: Optional[str] = None) -> Dict[str, Any]:
        stmts = self.get_statements(entity_id=entity_id)
        if not stmts:
            stmts = self.get_statements(canonical_id=entity_id)
        if not stmts:
            return {"first_seen": None, "last_seen": None, "updated_since_last": False, "datasets": []}
        first_seen = min(s.first_seen for s in stmts)
        last_seen = max(s.last_seen for s in stmts)
        datasets = sorted({s.dataset for s in stmts})
        updated_since = bool(last_screened_at and last_seen > last_screened_at)
        return {
            "first_seen": first_seen,
            "last_seen": last_seen,
            "updated_since_last": updated_since,
            "datasets": datasets,
        }

    def count_statements(self, dataset: Optional[str] = None) -> int:
        with self._connect() as conn:
            if dataset:
                row = conn.execute("SELECT COUNT(*) AS c FROM ftm_statements WHERE dataset = ?", (dataset,)).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) AS c FROM ftm_statements").fetchone()
            return int(row["c"])


_DEFAULT_STORE: Optional[StatementStore] = None


def get_default_ftm_store() -> StatementStore:
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        _DEFAULT_STORE = StatementStore()
    return _DEFAULT_STORE
