"""Offline Ownership Structure panel builder for organisation hits (Part 3).

Sources queried strictly offline, in order:
1. Parents, subsidiaries and linked parties stated in the list record (e.g. OFAC 'Linked To:').
2. The entity's own FollowTheMoney (FtM) relationships already in the local store.
3. Local registry data if loaded (MCA / GLEIF / Open Ownership).
4. Any saved ownership checks for that entity in the local database.

Never alters a hit's screening grade. Flags 'Owner flagged' for information only
if a linked owner/party returns a Likely match on local lists.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from modules.common.paths import get_logs_dir
from modules.ownership.examples import extract_linked_parties_from_record

logger = logging.getLogger(__name__)

PANEL_HEADER = (
    "From open data; may be incomplete. KYC declaration remains the primary source."
)
EMPTY_STATE_TEXT = (
    "No ownership or linked-party information is available offline for this organisation. "
    "Use 'Run ownership check' to enter details from KYC declarations or official filings."
)


def _is_person_type(entity_type: Optional[str]) -> bool:
    return str(entity_type or "").strip().lower() in ("individual", "person", "ind")


def _extract_ftm_relationships(entity_name: str, ftm_store: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Query offline FtM store for relationships touching entity_name (best-effort)."""
    rows: List[Dict[str, Any]] = []
    if not entity_name:
        return rows
    try:
        if ftm_store is None:
            import sys
            mod = sys.modules.get("modules.ftm.store")
            if mod is None or not hasattr(mod, "get_default_ftm_store"):
                return rows
            ftm_store = mod.get_default_ftm_store()
        if hasattr(ftm_store, "get_related_entities"):
            related = ftm_store.get_related_entities(entity_name) or []
            for rel in related[:15]:
                rows.append({
                    "party": str(rel.get("name") or rel.get("entity_name") or "").strip(),
                    "relationship": str(rel.get("relationship") or rel.get("schema") or "Linked relationship"),
                    "source": "Local relationship store",
                    "date": str(rel.get("date") or "Date not stated"),
                    "verification": "From open data (unverified)",
                })
    except Exception as exc:
        logger.debug("FtM store lookup skipped for %s: %s", entity_name, exc)
    return [r for r in rows if r["party"]]


def _extract_registry_relationships(
    entity_name: str,
    registry_rows: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Return pre-loaded local registry parent/subsidiary rows if available."""
    if not registry_rows:
        return []
    out: List[Dict[str, Any]] = []
    for r in registry_rows[:15]:
        party = str(r.get("owner") or r.get("parent_name") or r.get("party") or "").strip()
        if not party:
            continue
        out.append({
            "party": party,
            "relationship": str(r.get("relationship") or "Parent / shareholder"),
            "source": str(r.get("source") or "Local registry data"),
            "date": str(r.get("date") or "Date not stated"),
            "verification": str(r.get("verification") or "Registry record (unverified)"),
        })
    return out


def _extract_saved_checks(entity_name: str, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Query local screening.db for saved ownership checks matching entity_name."""
    out: List[Dict[str, Any]] = []
    path = db_path or (get_logs_dir() / "screening.db")
    if not path.is_file():
        return out
    try:
        conn = sqlite3.connect(str(path), timeout=2.0)
        cur = conn.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='ownership_checks'"
        )
        if not cur.fetchone():
            conn.close()
            return out
        cur.execute(
            "SELECT id, target_name, status, created_at FROM ownership_checks "
            "WHERE LOWER(target_name) = LOWER(?) ORDER BY id DESC LIMIT 5",
            (entity_name.strip(),),
        )
        for check_id, tname, status, created_at in cur.fetchall():
            out.append({
                "party": f"Saved check #{check_id}: {tname}",
                "relationship": f"Previous ownership check ({status or 'Saved'})",
                "source": "Saved ownership check",
                "date": str(created_at or "Date not stated")[:10],
                "verification": "Previously reviewed",
            })
        conn.close()
    except Exception as exc:
        logger.debug("Saved ownership checks lookup skipped for %s: %s", entity_name, exc)
    return out


def build_ownership_panel_data(
    entity_name: str,
    entity_type: str = "organisation",
    source_id: str = "",
    record_id: str = "",
    record: Optional[Dict[str, Any]] = None,
    screen_fn: Optional[Callable[[str, str], Dict[str, Any]]] = None,
    ftm_store: Optional[Any] = None,
    registry_rows: Optional[List[Dict[str, Any]]] = None,
    db_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Build offline Ownership Structure panel payload for an organisation hit.

    Returns None for individuals/persons so the panel is absent for persons.
    Never modifies any hit grade; returns 'owner_flagged' as information only.
    """
    if _is_person_type(entity_type):
        return None

    t0 = time.perf_counter()
    items: List[Dict[str, Any]] = []
    seen_parties = set()

    # 1. Stated in the list record (e.g. OFAC 'Linked To:')
    for lp in extract_linked_parties_from_record(record):
        key = lp.lower()
        if key not in seen_parties:
            seen_parties.add(key)
            items.append({
                "order": 1,
                "party": lp,
                "relationship": "Stated as linked in list record",
                "source": f"List record ({source_id} {record_id})".strip(),
                "date": "Current loaded list",
                "verification": "From list record (unverified)",
            })

    # 2. Local FtM relationships
    for rel in _extract_ftm_relationships(entity_name, ftm_store=ftm_store):
        key = rel["party"].lower()
        if key not in seen_parties:
            seen_parties.add(key)
            rel["order"] = 2
            items.append(rel)

    # 3. Local registry data (MCA / GLEIF / Open Ownership) if loaded
    if registry_rows is None:
        try:
            from modules.registries.local_cache import lookup_registry_relationships
            registry_rows = lookup_registry_relationships(entity_name)
        except Exception as exc:
            logger.debug("Local registry lookup skipped for %s: %s", entity_name, exc)
            registry_rows = []
    for reg in _extract_registry_relationships(entity_name, registry_rows=registry_rows):
        key = reg["party"].lower()
        if key not in seen_parties:
            seen_parties.add(key)
            reg["order"] = 3
            items.append(reg)

    # 4. Saved ownership checks in local DB
    for sc in _extract_saved_checks(entity_name, db_path=db_path):
        sc["order"] = 4
        items.append(sc)

    # Screen each owner/linked party offline (best-effort, capped for <2s latency)
    owner_flagged = False
    if items and screen_fn is not None:
        for item in items[:10]:
            if item["order"] == 4:
                item["grade"] = "Saved record"
                continue
            try:
                res = screen_fn(item["party"], "company") or {}
                grade = str(res.get("tier") or "NO_MATCH")
                item["grade"] = grade
                if grade == "POTENTIAL_MATCH":
                    owner_flagged = True
            except Exception:
                item["grade"] = "NOT_CHECKED"
    else:
        for item in items:
            item["grade"] = "Saved record" if item["order"] == 4 else "NOT_CHECKED"

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "header": PANEL_HEADER,
        "empty_text": EMPTY_STATE_TEXT,
        "entity_name": entity_name,
        "items": items,
        "owner_flagged": owner_flagged,
        "elapsed_ms": elapsed_ms,
    }
