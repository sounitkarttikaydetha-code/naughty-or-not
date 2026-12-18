"""Admin-only FollowTheMoney JSON exporter for screening and ownership results."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from typing import Any, Dict, List, Optional, Sequence

from followthemoney.proxy import EntityProxy
from followthemoney.statement import Statement

from modules.common.admin_auth import get_admin_status, is_current_user_admin
from modules.ftm.mappers import map_ownership_graph_to_ftm, map_sanctions_entity_to_ftm
from modules.ftm.store import StatementStore, get_default_ftm_store

logger = logging.getLogger(__name__)


def _require_admin(is_admin: Optional[bool] = None) -> Dict[str, Any]:
    status = get_admin_status()
    allowed = bool(status.get("is_admin")) if is_admin is None else bool(is_admin)
    if not allowed:
        raise PermissionError("Administrator privileges are required to export FollowTheMoney JSON.")
    return status


def _proxies_to_ftm_payload(
    proxies: Sequence[EntityProxy],
    *,
    export_kind: str,
    actor: str,
    query: str = "",
    store: Optional[StatementStore] = None,
) -> Dict[str, Any]:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    serialized = [p.to_dict() for p in proxies]
    stmts: List[Dict[str, Any]] = []
    for p in proxies:
        if not p.id:
            continue
        for st in Statement.from_entity(p, dataset=f"export_{export_kind}", first_seen=ts, last_seen=ts):
            if st.prop == "id" or not st.value:
                continue
            stmts.append(
                {
                    "id": Statement.make_key(f"export_{export_kind}", p.id, st.prop, st.value, st.external),
                    "entity_id": p.id,
                    "canonical_id": p.id,
                    "schema": st.schema,
                    "prop": st.prop,
                    "prop_type": st.prop_type,
                    "value": st.value,
                    "dataset": f"export_{export_kind}",
                    "lang": st.lang,
                    "original_value": st.original_value,
                    "first_seen": ts,
                    "last_seen": ts,
                    "external": st.external,
                    "origin": st.origin,
                }
            )
    if store is not None and serialized:
        store.set_clearance_meta(
            f"export:{export_kind}:{ts}",
            "ftm_export_audit",
            {
                "export_kind": export_kind,
                "actor": actor,
                "query": query,
                "entity_count": len(serialized),
                "exported_at": ts,
            },
        )
    logger.info("FtM JSON export kind=%s actor=%s entities=%d", export_kind, actor, len(serialized))
    return {
        "format": "followthemoney",
        "ftm_version": "4.13.0",
        "export_kind": export_kind,
        "exported_at": ts,
        "actor": actor,
        "query": query,
        "entity_count": len(serialized),
        "datasets": store.get_datasets() if store is not None else [],
        "entities": serialized,
        "statements": stmts,
    }


def export_screening_ftm_json(
    query: str,
    results_by_source: Dict[str, Any],
    *,
    is_admin: Optional[bool] = None,
    store: Optional[StatementStore] = None,
) -> str:
    """Export screening hits as FollowTheMoney JSON (admin-only, logged)."""
    status = _require_admin(is_admin)
    actor = str(status.get("current_user") or "unknown")
    proxies: List[EntityProxy] = []
    seen_ids = set()

    for src, data in (results_by_source or {}).items():
        hits: List[Dict[str, Any]] = []
        if isinstance(data, dict):
            hits.extend(data.get("red_hits") or [])
            hits.extend(data.get("orange_hits") or [])
            hits.extend(data.get("info_hits") or [])
            bh = data.get("best_hit")
            if isinstance(bh, dict) and bh.get("source_id") and bh.get("source_id") != "—":
                hits.append(bh)
        for h in hits:
            sid = str(h.get("source_id") or "")
            if not sid or sid == "—":
                continue
            ent = h.get("entity") or {}
            name = str(h.get("primary_name") or ent.get("name") or "")
            if not name or name == "—":
                continue
            ds = str(h.get("source_list") or src)
            key = (ds, sid)
            if key in seen_ids:
                continue
            seen_ids.add(key)
            sd = ent.get("sourceData") or {}
            progs = sd.get("program") if isinstance(sd.get("program"), list) else ([h.get("program")] if h.get("program") else [])
            proxies.extend(
                map_sanctions_entity_to_ftm(
                    dataset=ds,
                    source_id=sid,
                    name=name,
                    entity_type=h.get("entity_type") or ent.get("entityType"),
                    aliases=ent.get("altNames") or [],
                    programs=progs,
                    remarks=str(sd.get("remarks") or ""),
                    addresses=ent.get("addresses") or [],
                    raw_fields=ent.get("raw_fields") or {},
                )
            )

    payload = _proxies_to_ftm_payload(
        proxies,
        export_kind="screening",
        actor=actor,
        query=query,
        store=store or get_default_ftm_store(),
    )
    return json.dumps(payload, indent=2, ensure_ascii=False)


def export_ownership_ftm_json(
    ubo_result: Any,
    *,
    is_admin: Optional[bool] = None,
    store: Optional[StatementStore] = None,
) -> str:
    """Export an Ownership Check result graph as FollowTheMoney JSON (admin-only, logged)."""
    status = _require_admin(is_admin)
    actor = str(status.get("current_user") or "unknown")
    cp_name = getattr(ubo_result, "target_name", None) or (ubo_result.get("target_name") if isinstance(ubo_result, dict) else "Counterparty")
    cp_jur = getattr(ubo_result, "target_jurisdiction", "") if not isinstance(ubo_result, dict) else ubo_result.get("target_jurisdiction", "")
    cp_reg = getattr(ubo_result, "registration_number", "") if not isinstance(ubo_result, dict) else ubo_result.get("registration_number", "")
    check_id = str(getattr(ubo_result, "check_id", "") or (ubo_result.get("check_id") if isinstance(ubo_result, dict) else "") or cp_name)
    holdings = getattr(ubo_result, "holdings", None) or (ubo_result.get("holdings") if isinstance(ubo_result, dict) else []) or []
    key_persons = getattr(ubo_result, "key_persons", None) or (ubo_result.get("key_persons") if isinstance(ubo_result, dict) else []) or []
    controls = getattr(ubo_result, "control_relations", None) or (ubo_result.get("control_relations") if isinstance(ubo_result, dict) else []) or []

    proxies = map_ownership_graph_to_ftm(
        check_id=check_id,
        counterparty_name=str(cp_name),
        counterparty_jurisdiction=str(cp_jur or ""),
        counterparty_reg_no=str(cp_reg or ""),
        holdings=holdings,
        key_persons=key_persons,
        control_relations=controls,
    )
    payload = _proxies_to_ftm_payload(
        proxies,
        export_kind="ownership",
        actor=actor,
        query=str(cp_name),
        store=store or get_default_ftm_store(),
    )
    return json.dumps(payload, indent=2, ensure_ascii=False)
