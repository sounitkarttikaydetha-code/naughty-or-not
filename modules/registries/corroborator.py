"""Part B1 corroboration engine: compares KYC declarations against open registries."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Sequence

from modules.ftm.store import StatementStore

VERIFICATION_SELF_DECLARED = "Self-declared"
VERIFICATION_DOCUMENT_SEEN = "Document seen"
VERIFICATION_CORROBORATED = "Registry-corroborated"
VERIFICATION_CONFLICT = "Registry conflict"


def corroborate_ownership_structure(
    *,
    counterparty_name: str,
    counterparty_jurisdiction: str = "",
    counterparty_cin: str = "",
    counterparty_lei: str = "",
    declared_holdings: Sequence[Dict[str, Any]] = (),
    documents_seen: Optional[Dict[str, bool]] = None,
    mca: Optional[Any] = None,
    gleif: Optional[Any] = None,
    bods: Optional[Any] = None,
    sanctions_screen_fn: Optional[Callable[[str], bool]] = None,
    ftm_store: Optional[StatementStore] = None,
) -> Dict[str, Any]:
    """Corroborate KYC declarations against MCA, GLEIF, and BODS without overriding KYC as primary source."""
    flags: List[Dict[str, str]] = []
    registry_records: List[Dict[str, Any]] = []
    docs = documents_seen or {}
    has_doc_seen = bool(docs.get("ownership_chart") or docs.get("id_proof") or docs.get("incorporation_cert"))

    # 1. MCA CIN check (whenever Indian reg no is supplied)
    mca_res: Optional[Dict[str, Any]] = None
    if mca is not None and (counterparty_cin or "india" in (counterparty_jurisdiction or "").lower()):
        if counterparty_cin:
            mca_res = mca.verify_cin(counterparty_cin)
            registry_records.append({"source": "MCA Company Master Data", "as_of": mca_res.get("as_of_label"), "data": mca_res})
            if not mca_res.get("found"):
                flags.append({"code": "MCA_NOT_FOUND", "severity": "HIGH", "message": f"Declared Indian CIN {counterparty_cin} not found in MCA master data."})
            else:
                for fmsg in mca_res.get("flags", []):
                    flags.append({"code": "MCA_STATUS_FLAG", "severity": "HIGH", "message": fmsg})
                for sh in mca_res.get("shell_indicators", []):
                    flags.append({"code": "MCA_SHELL_INDICATOR", "severity": "MEDIUM", "message": f"MCA shell indicator: {sh}"})
            if ftm_store is not None:
                ents = mca.to_ftm_entities(counterparty_cin)
                if ents:
                    ftm_store.upsert_entities(ents, dataset="in_mca_master")

    # 2. GLEIF accounting parent check
    gleif_res: Optional[Dict[str, Any]] = None
    if gleif is not None and (counterparty_lei or counterparty_name):
        gleif_res = gleif.lookup(counterparty_lei or counterparty_name)
        if gleif_res.get("found"):
            registry_records.append({"source": "GLEIF Golden Copy", "label": gleif_res.get("label"), "data": gleif_res})
            ult = gleif_res.get("ultimate_parent")
            if ult and ult.get("legal_name"):
                ult_name = ult["legal_name"]
                if not any(ult_name.lower() in str(h.get("shareholder_name", "")).lower() for h in declared_holdings):
                    flags.append({
                        "code": "GLEIF_UNDECLARED_PARENT",
                        "severity": "MEDIUM",
                        "message": f"GLEIF reports ultimate accounting parent '{ult_name}' ({gleif_res.get('label')}) not in declared holdings.",
                    })
                if sanctions_screen_fn and sanctions_screen_fn(ult_name):
                    flags.append({
                        "code": "GLEIF_PARENT_SANCTIONED",
                        "severity": "HIGH",
                        "message": f"GLEIF ultimate accounting parent '{ult_name}' matches a sanctioned profile.",
                    })
            if ftm_store is not None:
                ents = gleif.to_ftm_entities(counterparty_lei or counterparty_name)
                if ents:
                    ftm_store.upsert_entities(ents, dataset="gleif_golden_copy")

    # 3. BODS / PSC beneficial owner corroboration
    bods_owners: List[Dict[str, Any]] = []
    if bods is not None and counterparty_name:
        bods_owners = bods.get_beneficial_owners(counterparty_name)
        if bods_owners:
            registry_records.append({"source": "Open Ownership BODS", "data": bods_owners})
            for bo in bods_owners:
                bo_name = str(bo.get("owner_name") or "").strip()
                if bo_name and sanctions_screen_fn and sanctions_screen_fn(bo_name):
                    flags.append({
                        "code": "BODS_OWNER_SANCTIONED",
                        "severity": "HIGH",
                        "message": f"BODS/PSC beneficial owner '{bo_name}' matches a sanctioned profile.",
                    })
                matched_dec = next(
                    (h for h in declared_holdings if str(h.get("shareholder_name", "")).strip().lower() == bo_name.lower()),
                    None,
                )
                if matched_dec is None:
                    flags.append({
                        "code": "BODS_UNDECLARED_OWNER",
                        "severity": "MEDIUM",
                        "message": f"BODS/PSC shows undeclared beneficial owner '{bo_name}' ({bo.get('share_pct')}%).",
                    })
                elif bo.get("share_pct") is not None and matched_dec.get("share_pct") is not None:
                    delta = abs(float(bo["share_pct"]) - float(matched_dec["share_pct"]))
                    if delta > 5.0:
                        flags.append({
                            "code": "STAKE_MISMATCH",
                            "severity": "MEDIUM",
                            "message": f"Stake for '{bo_name}' differs materially: KYC {matched_dec['share_pct']}% vs BODS {bo['share_pct']}%.",
                        })
            if ftm_store is not None:
                ents = bods.to_ftm_entities(counterparty_name)
                if ents:
                    ftm_store.upsert_entities(ents, dataset="open_ownership_bods")

    # 4. Line-level verification markers (KYC remains primary source)
    corroborated_lines: List[Dict[str, Any]] = []
    bods_by_name = {str(b.get("owner_name") or "").strip().lower(): b for b in bods_owners}
    for h in declared_holdings:
        sname = str(h.get("shareholder_name") or "").strip()
        spct = h.get("share_pct")
        bo = bods_by_name.get(sname.lower())
        if bo is not None:
            if bo.get("share_pct") is not None and spct is not None and abs(float(bo["share_pct"]) - float(spct)) > 5.0:
                status = VERIFICATION_CONFLICT
            else:
                status = VERIFICATION_CORROBORATED
        elif has_doc_seen or h.get("verification_level") == VERIFICATION_DOCUMENT_SEEN:
            status = VERIFICATION_DOCUMENT_SEEN
        else:
            status = VERIFICATION_SELF_DECLARED

        corroborated_lines.append({**dict(h), "verification_status": status})

    return {
        "primary_source": "KYC declaration (per Sanctions Compliance SOP)",
        "lines": corroborated_lines,
        "flags": flags,
        "mca": mca_res,
        "gleif": gleif_res,
        "bods": bods_owners,
        "registry_records": registry_records,
        "risk_factors": {
            "registry_conflict_count": sum(1 for l in corroborated_lines if l["verification_status"] == VERIFICATION_CONFLICT),
            "high_severity_flags": sum(1 for f in flags if f["severity"] == "HIGH"),
            "medium_severity_flags": sum(1 for f in flags if f["severity"] == "MEDIUM"),
        },
    }
