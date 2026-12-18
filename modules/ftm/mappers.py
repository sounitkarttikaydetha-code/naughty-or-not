"""FollowTheMoney entity and relationship mappers for all Clearance Check sources and UBO graphs."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence

from followthemoney import model as ftm_model
from followthemoney.proxy import EntityProxy

from modules.ftm.store import deterministic_entity_id

_AUTHORITY_MAP = {
    "us_ofac": "US OFAC",
    "us_csl": "US Consolidated Screening List",
    "uk_csl": "UK FCDO Sanctions List",
    "eu_csl": "EU Consolidated Financial Sanctions",
    "un_csl": "UN Security Council Consolidated List",
    "in_mha_first_schedule": "India MHA UAPA First Schedule",
    "in_mha_fourth_schedule": "India MHA UAPA Fourth Schedule",
    "in_mha_unlawful_assoc": "India MHA UAPA Unlawful Associations",
    "bis_aircraft": "US BIS Aircraft Export Controls",
    "eu_air_safety": "EU Air Safety List",
    "faa_iasa": "US FAA IASA",
    "fatf": "FATF High-Risk & Monitored Jurisdictions",
}

_SOURCE_URL_MAP = {
    "us_ofac": "https://sanctionssearch.ofac.treas.gov/",
    "us_csl": "https://www.trade.gov/consolidated-screening-list",
    "uk_csl": "https://www.gov.uk/government/publications/the-uk-sanctions-list",
    "eu_csl": "https://data.europa.eu/data/datasets/consolidated-list-of-persons-groups-and-entities-subject-to-eu-financial-sanctions",
    "un_csl": "https://www.un.org/securitycouncil/content/un-sc-consolidated-list",
    "fatf": "https://www.fatf-gafi.org/en/topics/high-risk-and-other-monitored-jurisdictions.html",
}

_PASSPORT_RE = re.compile(r"(?i)\bPassport(?:\s+No\.?)?\s*[:#-]?\s*([A-Z0-9\-]{5,24})")
_IMO_RE = re.compile(r"(?i)\bIMO\s*[:#-]?\s*(\d{7})\b")
_ID_RE = re.compile(
    r"(?i)\b(National\s+ID|Registration\s+(?:ID|Number|No\.?)|Tax\s+ID|CIN|INN|OGRN|SSN)\s*[:#-]?\s*([A-Z0-9/\-]{4,24})"
)
_LINKED_TO_RE = re.compile(r"(?i)Linked\s+To:\s*([^;\n]+)")


def _choose_schema(entity_type: Optional[str]) -> str:
    et = (entity_type or "").strip().lower()
    if et in ("person", "individual"):
        return "Person"
    if et in ("vessel", "ship"):
        return "Vessel"
    if et in ("aircraft", "airplane"):
        return "Airplane"
    if et in ("company", "business"):
        return "Company"
    if et in ("organization", "organisation", "entity", "group"):
        return "Organization"
    return "LegalEntity"


def _add_if(proxy: EntityProxy, prop: str, value: Any) -> None:
    if value is None:
        return
    s = str(value).strip()
    if not s or s in ("-0-", "—"):
        return
    if prop in proxy.schema.properties:
        proxy.add(prop, s, quiet=True)


def map_sanctions_entity_to_ftm(
    *,
    dataset: str,
    source_id: str,
    name: str,
    entity_type: Optional[str] = None,
    aliases: Optional[Sequence[str]] = None,
    programs: Optional[Sequence[str]] = None,
    remarks: str = "",
    addresses: Optional[Sequence[str]] = None,
    countries: Optional[Sequence[str]] = None,
    birth_dates: Optional[Sequence[str]] = None,
    imo_number: Optional[str] = None,
    call_sign: Optional[str] = None,
    vessel_flag: Optional[str] = None,
    listing_date: Optional[str] = None,
    source_url: Optional[str] = None,
    raw_fields: Optional[Dict[str, Any]] = None,
) -> List[EntityProxy]:
    """Emit FtM entities (core entity + Sanction + Address + Identification/Passport + edges) for one record."""
    if not dataset or not source_id or not name:
        raise ValueError("dataset, source_id, and name are required for FtM mapping")

    ds = dataset.strip().lower()
    sid = str(source_id).strip()
    schema_name = _choose_schema(entity_type)
    eid = deterministic_entity_id(ds, sid)

    main = ftm_model.make_entity(schema_name)
    main.id = eid
    _add_if(main, "name", name)
    for al in aliases or []:
        _add_if(main, "alias", al)
    _add_if(main, "notes", remarks)
    _add_if(main, "topics", "sanction")

    for c in countries or []:
        _add_if(main, "country", c)

    if schema_name == "Person":
        for bd in birth_dates or []:
            _add_if(main, "birthDate", bd)
    if schema_name == "Vessel":
        _add_if(main, "imoNumber", imo_number)
        _add_if(main, "callSign", call_sign)
        _add_if(main, "flag", vessel_flag)
    if schema_name == "Airplane":
        _add_if(main, "registrationNumber", imo_number or (raw_fields or {}).get("tail_number"))
        _add_if(main, "serialNumber", (raw_fields or {}).get("msn"))
        _add_if(main, "model", (raw_fields or {}).get("aircraft_type"))

    raw = raw_fields or {}
    _add_if(main, "sourceUrl", source_url or raw.get("source_list_url") or raw.get("source_url") or _SOURCE_URL_MAP.get(ds))

    entities: List[EntityProxy] = [main]

    # Source record identifier
    rec_ident = ftm_model.make_entity("Identification")
    rec_ident.id = deterministic_entity_id(ds, f"{sid}:record_id", prefix="id")
    _add_if(rec_ident, "holder", eid)
    _add_if(rec_ident, "number", sid)
    _add_if(rec_ident, "recordId", sid)
    _add_if(rec_ident, "authority", _AUTHORITY_MAP.get(ds, ds))
    _add_if(rec_ident, "type", "source_record_id")
    entities.append(rec_ident)

    # Sanction entity
    sanc = ftm_model.make_entity("Sanction")
    sanc.id = deterministic_entity_id(ds, f"{sid}:sanction", prefix="sn")
    _add_if(sanc, "entity", eid)
    _add_if(sanc, "authority", _AUTHORITY_MAP.get(ds, ds))
    _add_if(sanc, "authorityId", sid)
    _add_if(sanc, "recordId", sid)
    for prog in programs or []:
        _add_if(sanc, "program", prog)
    unsc_id = raw.get("UN Reference Number") or raw.get("REFERENCE_NUMBER") or raw.get("unitedNationId") or raw.get("un_ref")
    if unsc_id:
        _add_if(sanc, "unscId", unsc_id)
    _add_if(sanc, "listingDate", listing_date or raw.get("start_date") or raw.get("publication_date"))
    _add_if(sanc, "sourceUrl", source_url or raw.get("source_list_url") or raw.get("source_url") or _SOURCE_URL_MAP.get(ds))
    _add_if(sanc, "reason", remarks[:500] if remarks else None)
    entities.append(sanc)

    # Addresses
    for idx, addr_text in enumerate(addresses or []):
        addr_clean = str(addr_text or "").strip()
        if not addr_clean or addr_clean in ("-0-", "—"):
            continue
        addr = ftm_model.make_entity("Address")
        addr.id = deterministic_entity_id(ds, f"{sid}:addr:{idx}:{addr_clean[:64]}", prefix="ad")
        _add_if(addr, "full", addr_clean)
        _add_if(main, "address", addr_clean)
        _add_if(main, "addressEntity", addr.id)
        entities.append(addr)

    # Passports & official IDs extracted from remarks
    if remarks:
        for pno in _PASSPORT_RE.findall(remarks):
            pp = ftm_model.make_entity("Passport")
            pp.id = deterministic_entity_id(ds, f"{sid}:pp:{pno}", prefix="pp")
            _add_if(pp, "holder", eid)
            _add_if(pp, "passportNumber", pno)
            _add_if(pp, "number", pno)
            if schema_name == "Person":
                _add_if(main, "passportNumber", pno)
            entities.append(pp)

        for imo in _IMO_RE.findall(remarks):
            if schema_name == "Vessel":
                _add_if(main, "imoNumber", imo)
            ident = ftm_model.make_entity("Identification")
            ident.id = deterministic_entity_id(ds, f"{sid}:imo:{imo}", prefix="id")
            _add_if(ident, "holder", eid)
            _add_if(ident, "number", imo)
            _add_if(ident, "type", "IMO")
            entities.append(ident)

        for id_type, id_val in _ID_RE.findall(remarks):
            ident = ftm_model.make_entity("Identification")
            ident.id = deterministic_entity_id(ds, f"{sid}:{id_type}:{id_val}", prefix="id")
            _add_if(ident, "holder", eid)
            _add_if(ident, "number", id_val)
            _add_if(ident, "type", id_type.strip())
            entities.append(ident)

        for linked_name in _LINKED_TO_RE.findall(remarks):
            ln = linked_name.strip()
            if ln and schema_name == "Person":
                other = ftm_model.make_entity("LegalEntity")
                other.id = deterministic_entity_id(ds, f"{sid}:linked:{ln}", prefix="le")
                _add_if(other, "name", ln)
                assoc = ftm_model.make_entity("Associate")
                assoc.id = deterministic_entity_id(ds, f"{sid}:assoc:{ln}", prefix="as")
                _add_if(assoc, "person", eid)
                _add_if(assoc, "associate", other.id)
                _add_if(assoc, "relationship", "Linked To")
                entities.extend([other, assoc])

    return entities


def map_india_mha_entity_to_ftm(ent: Dict[str, Any], dataset: str) -> List[EntityProxy]:
    """Map an India MHA UAPA record dict to FtM entities (incl. parent_organization link)."""
    sid = str(ent.get("id") or "")
    name = str(ent.get("name") or "")
    schema_raw = str(ent.get("schema") or "Organization").lower()
    etype = "person" if schema_raw == "person" else "organization"
    proxies = map_sanctions_entity_to_ftm(
        dataset=dataset,
        source_id=sid,
        name=name,
        entity_type=etype,
        aliases=ent.get("aliases") or [],
        programs=[ent.get("schedule")] if ent.get("schedule") else [],
        remarks=str(ent.get("father_name") or ""),
        addresses=[ent["address"]] if ent.get("address") else [],
        countries=[ent["nationality"]] if ent.get("nationality") else ["IN"],
        birth_dates=[ent["dob"]] if ent.get("dob") else [],
        listing_date=ent.get("publication_date") or ent.get("notification_date"),
        source_url=ent.get("source_url"),
        raw_fields=ent,
    )
    parent = ent.get("parent_organization")
    if parent:
        main_id = proxies[0].id
        parent_ent = ftm_model.make_entity("Organization")
        parent_ent.id = deterministic_entity_id(dataset, f"parent:{parent}", prefix="org")
        _add_if(parent_ent, "name", parent)
        rel = ftm_model.make_entity("Ownership")
        rel.id = deterministic_entity_id(dataset, f"{sid}:parent:{parent}", prefix="own")
        _add_if(rel, "owner", parent_ent.id)
        _add_if(rel, "asset", main_id)
        _add_if(rel, "role", "Parent / Affiliated Organisation")
        proxies.extend([parent_ent, rel])
    return proxies


def map_aviation_record_to_ftm(rec: Dict[str, Any], dataset: str) -> List[EntityProxy]:
    """Map BIS aircraft, EU Air Safety, or FAA IASA record to FtM entities."""
    if dataset == "bis_aircraft":
        tail = str(
            rec.get("current_tail_number")
            or rec.get("tail_number")
            or rec.get("previous_tail_number")
            or rec.get("msn")
            or rec.get("owner_operator")
            or rec.get("id")
            or ""
        ).strip()
        if not tail:
            return []
        return map_sanctions_entity_to_ftm(
            dataset="bis_aircraft",
            source_id=f"{tail}:{rec.get('msn') or ''}",
            name=tail,
            entity_type="aircraft",
            aliases=[rec.get("msn")] if rec.get("msn") else [],
            programs=["EAR General Prohibition 10 / BIS Aircraft"],
            remarks=str(rec.get("remarks") or rec.get("owner_operator") or rec.get("operator") or ""),
            countries=[rec.get("country")] if rec.get("country") else [],
            listing_date=rec.get("publication_date"),
            source_url=rec.get("source_url"),
            raw_fields=rec,
        )
    if dataset == "eu_air_safety":
        carrier = str(rec.get("airline") or rec.get("airline_name") or rec.get("name") or rec.get("state") or rec.get("country") or "").strip()
        if not carrier:
            return []
        country = rec.get("state") or rec.get("country") or ""
        sid = str(rec.get("id") or f"{country}:{carrier}")
        return map_sanctions_entity_to_ftm(
            dataset="eu_air_safety",
            source_id=sid,
            name=carrier,
            entity_type="organization",
            programs=[rec.get("annex") or "EU Air Safety List"],
            countries=[country] if country else [],
            listing_date=rec.get("publication_date"),
            source_url=rec.get("source_url"),
            raw_fields=rec,
        )
    country = str(rec.get("country") or "").strip()
    if not country:
        return []
    sid = str(rec.get("id") or country)
    return map_sanctions_entity_to_ftm(
        dataset="faa_iasa",
        source_id=sid,
        name=f"Civil Aviation Authority ({country})",
        entity_type="organization",
        programs=[f"FAA IASA Category {rec.get('category', '')}".strip()],
        countries=[country] if country else [],
        listing_date=rec.get("publication_date"),
        source_url=rec.get("source_url"),
        raw_fields=rec,
    )


def map_territory_risk_to_ftm(
    *,
    country_name: str,
    country_code: str = "",
    authority: str = "FATF",
    program: str = "",
    program_url: str = "",
    status: str = "",
    listing_date: Optional[str] = None,
    reason: str = "",
    dataset: str = "territory_risk",
) -> List[EntityProxy]:
    """Map a high-risk or sanctioned jurisdiction into FtM Territory + Risk entities (FtM 4.11+)."""
    if not country_name:
        return []
    slug = country_name.strip().lower().replace(" ", "_")
    terr = ftm_model.make_entity("Territory")
    terr.id = deterministic_entity_id(dataset, f"terr:{slug}", prefix="tr")
    _add_if(terr, "name", country_name)
    _add_if(terr, "country", country_code or country_name)
    _add_if(terr, "territoryCode", country_code)
    _add_if(terr, "program", program or status)
    _add_if(terr, "topics", "sanction")

    risk = ftm_model.make_entity("Risk")
    risk.id = deterministic_entity_id(dataset, f"risk:{authority.lower()}:{slug}:{(program or status).lower()}", prefix="rk")
    _add_if(risk, "entity", terr.id)
    _add_if(risk, "authority", authority)
    _add_if(risk, "program", program or status)
    _add_if(risk, "programUrl", program_url)
    _add_if(risk, "listingDate", listing_date)
    _add_if(risk, "reason", reason or status)
    _add_if(risk, "status", status)
    _add_if(risk, "sourceUrl", program_url)
    _add_if(risk, "topics", "sanction")
    return [terr, risk]


def map_fatf_record_to_ftm(country_name: str, status: str, publication_date: Optional[str] = None, source_url: Optional[str] = None) -> List[EntityProxy]:
    """Map an FATF jurisdiction entry into FtM Territory + Risk entities."""
    return map_territory_risk_to_ftm(
        country_name=country_name,
        authority="FATF High-Risk & Monitored Jurisdictions",
        program=f"FATF {status}",
        program_url=source_url or _SOURCE_URL_MAP.get("fatf", ""),
        status=status,
        listing_date=publication_date,
        dataset="fatf",
    )


def map_ownership_graph_to_ftm(
    *,
    check_id: str,
    counterparty_name: str,
    counterparty_jurisdiction: str = "",
    counterparty_reg_no: str = "",
    holdings: Sequence[Any] = (),
    key_persons: Sequence[Any] = (),
    control_relations: Sequence[Any] = (),
) -> List[EntityProxy]:
    """Convert an Ownership Check graph into FtM entities (LegalEntity/Person/Company + Ownership/Directorship/Representation)."""
    entities: List[EntityProxy] = []
    party_ids: Dict[str, str] = {}

    def _get_or_make_party(name: str, etype: str = "company", reg_no: str = "", dob: str = "", jurisdiction: str = "") -> str:
        norm_key = name.strip().lower()
        if norm_key in party_ids:
            return party_ids[norm_key]
        schema_name = "Person" if (etype or "").lower() == "person" else "Company"
        eid = deterministic_entity_id(f"ubo:{check_id}", norm_key, prefix="ubo")
        proxy = ftm_model.make_entity(schema_name)
        proxy.id = eid
        _add_if(proxy, "name", name)
        _add_if(proxy, "country", jurisdiction)
        if schema_name == "Person":
            _add_if(proxy, "birthDate", dob)
        else:
            _add_if(proxy, "registrationNumber", reg_no)
        entities.append(proxy)
        party_ids[norm_key] = eid
        return eid

    _get_or_make_party(
        counterparty_name,
        etype="company",
        reg_no=counterparty_reg_no,
        jurisdiction=counterparty_jurisdiction,
    )

    for idx, h in enumerate(holdings):
        owner_name = getattr(h, "shareholder_name", None) or (h.get("shareholder_name") if isinstance(h, dict) else "")
        asset_name = getattr(h, "entity_name", None) or (h.get("entity_name") if isinstance(h, dict) else counterparty_name)
        pct = getattr(h, "share_pct", None) if not isinstance(h, dict) else h.get("share_pct")
        etype = getattr(h, "entity_type", "company") if not isinstance(h, dict) else h.get("entity_type", "company")
        dob = getattr(h, "dob", "") if not isinstance(h, dict) else h.get("dob", "")
        src_doc = getattr(h, "source_document", "") if not isinstance(h, dict) else h.get("source_document", "")
        if not owner_name or not asset_name:
            continue
        owner_id = _get_or_make_party(owner_name, etype=etype, dob=dob)
        asset_id = _get_or_make_party(asset_name, etype="company")
        own = ftm_model.make_entity("Ownership")
        own.id = deterministic_entity_id(f"ubo:{check_id}", f"own:{idx}:{owner_name}:{asset_name}", prefix="own")
        _add_if(own, "owner", owner_id)
        _add_if(own, "asset", asset_id)
        if pct is not None:
            _add_if(own, "percentage", str(pct))
        _add_if(own, "sourceUrl", src_doc)
        entities.append(own)

    for idx, kp in enumerate(key_persons):
        kp_name = getattr(kp, "name", None) or (kp.get("name") if isinstance(kp, dict) else "")
        tgt_name = getattr(kp, "target_name", None) or (kp.get("target_name") if isinstance(kp, dict) else counterparty_name)
        role = getattr(kp, "role", "director") if not isinstance(kp, dict) else kp.get("role", "director")
        dob = getattr(kp, "dob", "") if not isinstance(kp, dict) else kp.get("dob", "")
        if not kp_name:
            continue
        kp_id = _get_or_make_party(kp_name, etype="person", dob=dob)
        tgt_id = _get_or_make_party(tgt_name, etype="company")
        d = ftm_model.make_entity("Directorship")
        d.id = deterministic_entity_id(f"ubo:{check_id}", f"dir:{idx}:{kp_name}:{tgt_name}", prefix="dir")
        _add_if(d, "director", kp_id)
        _add_if(d, "organization", tgt_id)
        _add_if(d, "role", role)
        entities.append(d)

    for idx, cr in enumerate(control_relations):
        ctrl_name = getattr(cr, "controller_name", None) or (cr.get("controller_name") if isinstance(cr, dict) else "")
        tgt_name = getattr(cr, "target_name", None) or (cr.get("target_name") if isinstance(cr, dict) else counterparty_name)
        ctype = getattr(cr, "control_type", "control") if not isinstance(cr, dict) else cr.get("control_type", "control")
        desc = getattr(cr, "description", "") if not isinstance(cr, dict) else cr.get("description", "")
        legal_basis = getattr(cr, "legal_basis", "") if not isinstance(cr, dict) else cr.get("legal_basis", "")
        if not ctrl_name:
            continue
        ctrl_id = _get_or_make_party(ctrl_name, etype="company")
        tgt_id = _get_or_make_party(tgt_name, etype="company")
        ctrl = ftm_model.make_entity("Control")
        ctrl.id = deterministic_entity_id(f"ubo:{check_id}", f"ctrl:{idx}:{ctrl_name}:{tgt_name}", prefix="ctl")
        _add_if(ctrl, "controller", ctrl_id)
        _add_if(ctrl, "controlled", tgt_id)
        _add_if(ctrl, "controlType", ctype)
        _add_if(ctrl, "role", ctype)
        _add_if(ctrl, "summary", desc)
        _add_if(ctrl, "description", desc)
        _add_if(ctrl, "legalBasis", legal_basis)
        entities.append(ctrl)

    return entities
