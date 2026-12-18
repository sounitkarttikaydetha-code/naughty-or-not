"""Bridge between FollowTheMoney entities/statements and Clearance Check's screening & profile layers."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from followthemoney.proxy import EntityProxy

from modules.ftm.mappers import map_sanctions_entity_to_ftm, map_territory_risk_to_ftm
from modules.ftm.store import StatementStore, deterministic_entity_id, get_default_ftm_store


def entity_record_to_ftm_proxies(rec: Any) -> List[EntityProxy]:
    """Convert an EntityRecord (or dict) into FollowTheMoney EntityProxy objects."""
    if isinstance(rec, dict):
        dataset = str(rec.get("source") or rec.get("sourceList") or "unknown")
        source_id = str(rec.get("source_id") or rec.get("sourceID") or "")
        name = str(rec.get("name") or "")
        entity_type = rec.get("entity_type") or rec.get("entityType")
        aliases = rec.get("alt_names") or []
        sd = rec.get("source_data") or rec.get("sourceData") or {}
        raw = rec.get("raw_fields") or {}
    else:
        dataset = str(getattr(rec, "source", "unknown"))
        source_id = str(getattr(rec, "source_id", ""))
        name = str(getattr(rec, "name", ""))
        entity_type = getattr(rec, "entity_type", None)
        aliases = list(getattr(rec, "alt_names", ()) or ())
        sd = getattr(rec, "source_data", None) or {}
        raw = getattr(rec, "raw_fields", None) or {}

    programs = sd.get("program") if isinstance(sd, dict) else []
    if not isinstance(programs, list):
        programs = [str(programs)] if programs else []
    remarks = str(sd.get("remarks") or "") if isinstance(sd, dict) else ""
    addresses = list(getattr(rec, "addresses", ()) or ()) if not isinstance(rec, dict) else (rec.get("addresses") or [])
    imo = sd.get("imo") or raw.get("imo") if isinstance(sd, dict) else None
    call_sign = sd.get("callSign") if isinstance(sd, dict) else None
    vessel_flag = sd.get("vesselFlag") if isinstance(sd, dict) else None
    birth_dates = []
    if isinstance(raw, dict):
        for k in ("dob", "birth_date", "DOB"):
            if raw.get(k):
                birth_dates.append(str(raw[k]))

    return map_sanctions_entity_to_ftm(
        dataset=dataset,
        source_id=source_id,
        name=name,
        entity_type=entity_type,
        aliases=aliases,
        programs=programs,
        remarks=remarks,
        addresses=addresses,
        birth_dates=birth_dates,
        imo_number=str(imo) if imo else None,
        call_sign=str(call_sign) if call_sign else None,
        vessel_flag=str(vessel_flag) if vessel_flag else None,
        raw_fields=raw if isinstance(raw, dict) else {},
    )


def emit_records_to_ftm_store(
    records: Sequence[Any],
    dataset: str,
    *,
    store: Optional[StatementStore] = None,
    replace_dataset: bool = False,
) -> int:
    """Emit a batch of EntityRecords as FtM entities/statements into StatementStore."""
    target = store or get_default_ftm_store()
    all_proxies: List[EntityProxy] = []
    for rec in records:
        all_proxies.extend(entity_record_to_ftm_proxies(rec))
    return target.upsert_entities(all_proxies, dataset=dataset, replace_dataset=replace_dataset)


def sync_consolidated_profiles_to_ftm(
    profiles: Sequence[Dict[str, Any]],
    *,
    store: Optional[StatementStore] = None,
) -> int:
    """Record consolidated profile merge decisions and canonical IDs in StatementStore."""
    target = store or get_default_ftm_store()
    count = 0
    for prof in profiles:
        pid = str(prof.get("profile_id") or "")
        if not pid:
            continue
        evidence = {
            "merge_reason": prof.get("merge_reason") or "strong_evidence",
            "strong_ids": prof.get("strong_ids") or {},
            "sources": prof.get("sources") or [],
        }
        for rec in prof.get("records") or []:
            ds = str(rec.get("source_list") or "unknown")
            sid = str(rec.get("source_id") or "")
            if not sid:
                continue
            eid = deterministic_entity_id(ds, sid)
            target.record_resolver_decision(
                canonical_id=pid,
                entity_id=eid,
                decision="merge",
                rule_name=str(prof.get("merge_reason") or "strong_evidence"),
                evidence=evidence,
            )
            count += 1
        target.set_clearance_meta(
            pid,
            "consolidated_profile",
            {
                "profile_id": pid,
                "primary_name": prof.get("primary_name"),
                "sources": prof.get("sources"),
                "record_count": prof.get("record_count"),
            },
        )
    return count


def sync_territory_risks_to_ftm(
    *,
    country_name: str,
    iso2: str = "",
    fatf_status: Optional[str] = None,
    fatf_url: str = "",
    eu_high_risk: bool = False,
    eu_act_ref: str = "",
    eu_url: str = "",
    comprehensive_sanctions: Optional[Sequence[Dict[str, Any]]] = None,
    store: Optional[StatementStore] = None,
) -> int:
    """Persist FATF, EU high-risk, and comprehensive-sanctions territories as FtM Territory + Risk entities."""
    target = store or get_default_ftm_store()
    proxies: List[EntityProxy] = []
    if fatf_status and str(fatf_status).upper() not in ("NONE", "CLEAR", "NOT_LISTED", ""):
        proxies.extend(
            map_territory_risk_to_ftm(
                country_name=country_name,
                country_code=iso2,
                authority="FATF",
                program=f"FATF {fatf_status}",
                program_url=fatf_url,
                status=str(fatf_status),
                dataset="territory_risk",
            )
        )
    if eu_high_risk:
        proxies.extend(
            map_territory_risk_to_ftm(
                country_name=country_name,
                country_code=iso2,
                authority="European Union",
                program=eu_act_ref or "EU High-Risk Third Countries",
                program_url=eu_url,
                status="High-Risk Third Country",
                dataset="territory_risk",
            )
        )
    for reg in comprehensive_sanctions or []:
        proxies.extend(
            map_territory_risk_to_ftm(
                country_name=country_name,
                country_code=iso2,
                authority=str(reg.get("authority") or "Sanctions Authority"),
                program=str(reg.get("program") or "Comprehensive Sanctions"),
                program_url=str(reg.get("source_url") or ""),
                status="Comprehensive Sanctions",
                dataset="territory_risk",
            )
        )
    if not proxies:
        return 0
    return target.upsert_entities(proxies, dataset="territory_risk")
