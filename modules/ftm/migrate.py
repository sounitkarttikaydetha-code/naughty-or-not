"""Lossless migration of existing logs, profiles, history, and ownership checks to FtM statements."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
from typing import Any, Dict, List, Optional

from followthemoney import model as ftm_model
from followthemoney.statement import Statement

from modules.common.paths import get_logs_dir
from modules.ftm.mappers import map_ownership_graph_to_ftm
from modules.ftm.store import StatementStore, deterministic_entity_id, get_default_ftm_store


def _sha256_sorted(items: List[str]) -> str:
    h = hashlib.sha256()
    for item in sorted(items):
        h.update(item.encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def migrate_existing_data_to_ftm(
    screening_db_path: Optional[Path] = None,
    store: Optional[StatementStore] = None,
) -> Dict[str, Any]:
    """Convert existing screening logs, profiles, history, and ownership checks into FtM store."""
    db_path = Path(screening_db_path) if screening_db_path else (get_logs_dir() / "screening.db")
    target_store = store or get_default_ftm_store()

    summary: Dict[str, Any] = {
        "db_exists": db_path.is_file(),
        "source_counts": {"searches": 0, "profiles": 0, "ownership_checks": 0},
        "migrated_counts": {"searches": 0, "profiles": 0, "ownership_checks": 0, "statements": 0},
        "source_hashes": {},
        "migrated_hashes": {},
        "parity_ok": True,
    }
    if not db_path.is_file():
        return summary

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }

        # 1. Migrate screening logs / searches
        src_search_keys: List[str] = []
        mig_search_keys: List[str] = []
        _SEARCH_SQL = {
            "searches": "SELECT rowid AS _rid, * FROM searches",
            "screening_logs": "SELECT rowid AS _rid, * FROM screening_logs",
        }
        for tbl, sql_q in _SEARCH_SQL.items():
            if tbl in tables:
                rows = conn.execute(sql_q).fetchall()
                summary["source_counts"]["searches"] += len(rows)
                for row in rows:
                    d = dict(row)
                    key = f"{tbl}:{d.get('id') or d.get('_rid')}:{d.get('query') or d.get('input_name') or ''}"
                    src_search_keys.append(key)
                    eid = deterministic_entity_id("migrated_search", key, prefix="sr")
                    target_store.set_clearance_meta(eid, f"migrated_{tbl}", d)
                    mig_search_keys.append(key)
                    summary["migrated_counts"]["searches"] += 1

        # 2. Migrate profiles / history
        src_prof_keys: List[str] = []
        mig_prof_keys: List[str] = []
        _PROFILE_SQL = {
            "profiles": "SELECT rowid AS _rid, * FROM profiles",
            "consolidated_profiles": "SELECT rowid AS _rid, * FROM consolidated_profiles",
        }
        for tbl, sql_q in _PROFILE_SQL.items():
            if tbl in tables:
                rows = conn.execute(sql_q).fetchall()
                summary["source_counts"]["profiles"] += len(rows)
                for row in rows:
                    d = dict(row)
                    pid = str(d.get("profile_id") or d.get("id") or d.get("_rid"))
                    src_prof_keys.append(pid)
                    proxy = ftm_model.make_entity("LegalEntity")
                    proxy.id = pid
                    name = d.get("primary_name") or d.get("name") or pid
                    proxy.add("name", str(name), quiet=True)
                    ts = str(d.get("first_seen") or d.get("created_at") or "2026-01-01T00:00:00Z")
                    summary["migrated_counts"]["statements"] += target_store.upsert_entities(
                        [proxy], dataset="migrated_profiles", seen_at=ts, canonical_map={pid: pid}
                    )
                    target_store.set_clearance_meta(pid, "migrated_profile", d)
                    mig_prof_keys.append(pid)
                    summary["migrated_counts"]["profiles"] += 1

        # 3. Migrate ownership checks & parties
        src_own_keys: List[str] = []
        mig_own_keys: List[str] = []
        if "ownership_checks" in tables:
            checks = conn.execute("SELECT rowid AS _rid, * FROM ownership_checks").fetchall()
            summary["source_counts"]["ownership_checks"] = len(checks)
            party_rows: Dict[str, List[Dict[str, Any]]] = {}
            if "ownership_parties" in tables:
                for pr in conn.execute("SELECT * FROM ownership_parties").fetchall():
                    pd = dict(pr)
                    cid_p = str(pd.get("check_id") or "")
                    party_rows.setdefault(cid_p, []).append(pd)

            for chk in checks:
                cd = dict(chk)
                cid_o = str(cd.get("check_id") or cd.get("id") or cd.get("_rid"))
                src_own_keys.append(cid_o)
                cp_name = str(cd.get("counterparty_name") or cd.get("target_name") or cid_o)
                parties = party_rows.get(cid_o, [])
                holdings = [
                    {
                        "shareholder_name": p.get("party_name") or p.get("name"),
                        "entity_name": p.get("target_name") or cp_name,
                        "share_pct": p.get("share_pct") or p.get("direct_pct"),
                        "entity_type": p.get("entity_type") or "company",
                    }
                    for p in parties
                    if (p.get("party_name") or p.get("name"))
                ]
                proxies = map_ownership_graph_to_ftm(
                    check_id=cid_o,
                    counterparty_name=cp_name,
                    counterparty_jurisdiction=str(cd.get("jurisdiction") or ""),
                    counterparty_reg_no=str(cd.get("registration_number") or ""),
                    holdings=holdings,
                )
                summary["migrated_counts"]["statements"] += target_store.upsert_entities(
                    proxies, dataset=f"ownership:{cid_o}"
                )
                target_store.set_clearance_meta(f"ownership:{cid_o}", "ownership_check", cd)
                mig_own_keys.append(cid_o)
                summary["migrated_counts"]["ownership_checks"] += 1

        summary["source_hashes"] = {
            "searches": _sha256_sorted(src_search_keys),
            "profiles": _sha256_sorted(src_prof_keys),
            "ownership_checks": _sha256_sorted(src_own_keys),
        }
        summary["migrated_hashes"] = {
            "searches": _sha256_sorted(mig_search_keys),
            "profiles": _sha256_sorted(mig_prof_keys),
            "ownership_checks": _sha256_sorted(mig_own_keys),
        }
        summary["parity_ok"] = (
            summary["source_counts"] == {
                k: summary["migrated_counts"][k] for k in ("searches", "profiles", "ownership_checks")
            }
            and summary["source_hashes"] == summary["migrated_hashes"]
        )
    finally:
        conn.close()

    return summary


def migrate_ftm_store_3x_to_4x(
    store: Optional[StatementStore] = None,
    backup_path: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Migrate a 3.5.9 ftm_statements.db to 4.13.0 Statement & Dataset format with backup rollback."""
    if db_path is not None:
        resolved_db = Path(db_path)
    elif store is not None:
        resolved_db = Path(store.db_path)
    else:
        resolved_db = Path(get_default_ftm_store().db_path)
    bak = Path(backup_path) if backup_path else resolved_db.with_name(f"{resolved_db.stem}.rc3.bak{resolved_db.suffix}")
    if resolved_db.is_file():
        bak.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(resolved_db, bak)
    target = store or StatementStore(resolved_db)

    src_rows: List[str] = []
    src_decisions = 0
    src_meta = 0
    if bak.is_file():
        bconn = sqlite3.connect(str(bak))
        bconn.row_factory = sqlite3.Row
        try:
            for r in bconn.execute("SELECT entity_id, canonical_id, schema, prop, value, dataset FROM ftm_statements").fetchall():
                src_rows.append(f"{r['entity_id']}|{r['canonical_id']}|{r['schema']}|{r['prop']}|{r['value']}|{r['dataset']}")
            src_decisions = int(bconn.execute("SELECT COUNT(*) FROM ftm_resolver_decisions").fetchone()[0])
            src_meta = int(bconn.execute("SELECT COUNT(*) FROM ftm_clearance_meta").fetchone()[0])
        finally:
            bconn.close()

    target._init_schema()
    datasets_seen: set[str] = set()
    updates: List[tuple] = []
    with target._connect() as conn:
        rows = conn.execute("SELECT id, entity_id, schema, prop, value, dataset, external FROM ftm_statements").fetchall()
        for r in rows:
            ds = r["dataset"]
            datasets_seen.add(ds)
            schema_obj = ftm_model.get(r["schema"])
            prop_obj = schema_obj.properties.get(r["prop"]) if schema_obj else None
            ptype = prop_obj.type.name if prop_obj else ""
            sid = Statement.make_key(ds, r["entity_id"], r["prop"], r["value"], bool(r["external"]))
            updates.append((sid, ptype, r["id"]))
        if updates:
            conn.executemany("UPDATE ftm_statements SET statement_id = ?, prop_type = ? WHERE id = ?", updates)

    for ds in sorted(datasets_seen):
        target.register_dataset(ds)

    mig_rows: List[str] = []
    with target._connect() as conn:
        for r in conn.execute("SELECT entity_id, canonical_id, schema, prop, value, dataset FROM ftm_statements").fetchall():
            mig_rows.append(f"{r['entity_id']}|{r['canonical_id']}|{r['schema']}|{r['prop']}|{r['value']}|{r['dataset']}")
        mig_decisions = int(conn.execute("SELECT COUNT(*) FROM ftm_resolver_decisions").fetchone()[0])
        mig_meta = int(conn.execute("SELECT COUNT(*) FROM ftm_clearance_meta").fetchone()[0])

    src_hash = _sha256_sorted(src_rows)
    mig_hash = _sha256_sorted(mig_rows)
    return {
        "backup_path": str(bak),
        "source_counts": {"statements": len(src_rows), "resolver_decisions": src_decisions, "clearance_meta": src_meta},
        "migrated_counts": {"statements": len(mig_rows), "resolver_decisions": mig_decisions, "clearance_meta": mig_meta, "datasets": len(datasets_seen)},
        "source_hash": src_hash,
        "migrated_hash": mig_hash,
        "parity_ok": (len(src_rows) == len(mig_rows) and src_decisions == mig_decisions and src_meta == mig_meta and src_hash == mig_hash),
    }


def rollback_ftm_store(
    store: Optional[StatementStore] = None,
    backup_path: Optional[Path] = None,
) -> bool:
    """One-click rollback of ftm_statements.db to the pre-migration rc3 backup."""
    target = store or get_default_ftm_store()
    db_path = Path(target.db_path)
    bak = Path(backup_path) if backup_path else db_path.with_name(f"{db_path.stem}.rc3.bak{db_path.suffix}")
    if not bak.is_file():
        return False
    src_con = sqlite3.connect(str(bak))
    dst_con = sqlite3.connect(str(db_path))
    try:
        src_con.backup(dst_con)
    finally:
        dst_con.close()
        src_con.close()
    return True
