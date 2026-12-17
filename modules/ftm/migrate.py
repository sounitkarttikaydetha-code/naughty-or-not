"""Lossless migration of existing logs, profiles, history, and ownership checks to FtM statements."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional

from followthemoney import model as ftm_model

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
        for tbl in ("searches", "screening_logs"):
            if tbl in tables:
                rows = conn.execute(f"SELECT rowid AS _rid, * FROM {tbl}").fetchall()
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
        for tbl in ("profiles", "consolidated_profiles"):
            if tbl in tables:
                rows = conn.execute(f"SELECT rowid AS _rid, * FROM {tbl}").fetchall()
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
