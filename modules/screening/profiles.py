"""Consolidated entity profiles, merge/split logic, history tracking, and address flags (Part C)."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import yaml

from modules.common.paths import get_cache_dir
from modules.screening.identifiers import extract_candidate_identifiers


def normalize_id(val: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", (val or "").upper())

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PROFILE_CONFIG_PATH = PROJECT_ROOT / "config" / "profile_merge.yaml"

_SOURCE_LABELS = {
    "us_ofac": "OFAC",
    "us_csl": "US CSL",
    "uk_csl": "UK",
    "eu_csl": "EU",
    "un_csl": "UN",
    "in_mha": "India MHA",
}

_TIER_RANK = {
    "POTENTIAL_MATCH": 4,
    "POSSIBLE_MATCH_REVIEW": 3,
    "BELOW_THRESHOLD": 2,
    "INFORMATION": 2,
    "NO_MATCH": 1,
    "CLEAR": 0,
}

_NON_LATIN_RE = re.compile(r"[^\x00-\x7F\u00C0-\u024F\u1E00-\u1EFF]")
_UN_REF_RE = re.compile(r"\b([A-Z]{2,3}[ie]\.\d{3})\b", re.IGNORECASE)
_CIN_RE = re.compile(r"\b([LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})\b", re.IGNORECASE)
_LINKED_TO_RE = re.compile(r"Linked\s+To:\s*([^;\n]+)", re.IGNORECASE)


def load_profile_merge_config(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load profile merge configuration from config/profile_merge.yaml."""
    cfg_path = path or PROFILE_CONFIG_PATH
    if cfg_path.is_file():
        with open(cfg_path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
            if isinstance(data, dict):
                return data
    return {
        "version": "1.0",
        "address_match_enabled": True,
        "merge_rules": {
            "never_merge_on_name_alone": True,
            "split_on_conflicting_dob": True,
            "split_on_conflicting_exclusive_ids": True,
            "exclusive_id_types": ["imo", "passport", "national_id", "cin", "registration_no"],
        },
    }


def _norm_name(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (name or "").casefold())).strip()


_MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _extract_dobs(text: str) -> Set[str]:
    out: Set[str] = set()
    s = text or ""
    for m in re.findall(r"\b(19\d{2}|20[0-2]\d)[-/](\d{1,2})[-/](\d{1,2})\b", s):
        out.add(f"{m[0]}-{int(m[1]):02d}-{int(m[2]):02d}")
        out.add(m[0])
    for d, mo, y in re.findall(r"\b(\d{1,2})[-/](\d{1,2})[-/](19\d{2}|20[0-2]\d)\b", s):
        out.add(f"{y}-{int(mo):02d}-{int(d):02d}")
        out.add(y)
    for d, mon, y in re.findall(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\.?\s+(19\d{2}|20[0-2]\d)\b", s):
        m_num = _MONTH_MAP.get(mon[:3].lower())
        if m_num:
            out.add(f"{y}-{m_num:02d}-{int(d):02d}")
        out.add(y)
    for m in re.findall(r"\b(19\d{2}|20[0-2]\d)\b", s):
        out.add(m)
    return out


def _extract_record_dobs(
    rf: Dict[str, Any],
    sdata: Dict[str, Any],
    person: Optional[Dict[str, Any]] = None,
) -> Set[str]:
    """Extract DOBs strictly from official DOB fields (never listing/amendment/remark dates)."""
    chunks: List[str] = []
    if isinstance(person, dict) and person.get("birthDate"):
        chunks.append(str(person["birthDate"]))
    if isinstance(sdata, dict):
        if sdata.get("DOB"):
            chunks.append(str(sdata["DOB"]))
        for k in ("birthDates", "birthYears"):
            vals = sdata.get(k)
            if isinstance(vals, list):
                chunks.extend(str(v) for v in vals if v)
            elif vals:
                chunks.append(str(vals))

    for k in ("dob", "DOB", "D.O.B", "D.O.B.", "Date of Birth", "date_of_birth", "DATES_OF_BIRTH", "dates_of_birth"):
        v = rf.get(k)
        if isinstance(v, list):
            chunks.extend(str(x) for x in v if x)
        elif v:
            chunks.append(str(v))

    un_dob = rf.get("INDIVIDUAL_DATE_OF_BIRTH")
    for item in (un_dob if isinstance(un_dob, list) else ([un_dob] if isinstance(un_dob, dict) else [])):
        if isinstance(item, dict):
            for dk in ("DATE", "YEAR", "NOTE"):
                if item.get(dk):
                    chunks.append(str(item[dk]))

    eu_dob = rf.get("birthdate")
    for item in (eu_dob if isinstance(eu_dob, list) else ([eu_dob] if isinstance(eu_dob, dict) else [])):
        if isinstance(item, dict):
            for dk in ("birthdate", "year"):
                if item.get(dk):
                    chunks.append(str(item[dk]))

    # OFAC SDN encodes DOB inside remarks strictly prefixed by "DOB " or "alt. DOB "
    remarks = f"{sdata.get('remarks') or ''} ; {rf.get('remarks') or ''}"
    for m in re.findall(r"(?i)(?:^|[;\n])\s*(?:alt\.\s*)?DOB\s+([^;\n]+)", remarks):
        chunks.append(m.strip())

    return _extract_dobs(" ; ".join(c for c in chunks if c))


def _classify_alias_quality(alias_meta: str, cfg: Dict[str, Any]) -> str:
    low = (alias_meta or "").lower()
    markers = cfg.get("alias_quality_markers") or {}
    for tok in markers.get("low", ["low", "low quality", "fka"]):
        if tok in low:
            return "low_quality"
    for tok in markers.get("weak", ["weak aka", "weak"]):
        if tok in low:
            return "weak"
    return "strong"


def _extract_strong_ids(hit: Dict[str, Any]) -> Dict[str, Set[str]]:
    """Extract typed strong identifiers from a hit/record."""
    ids: Dict[str, Set[str]] = defaultdict(set)
    ent = hit.get("entity") or {}
    sdata = ent.get("sourceData") or {}
    rf = ent.get("raw_fields") or hit.get("raw_fields") or {}
    chunks = [
        str(hit.get("source_id") or ""),
        str(hit.get("matched_id") or ""),
        str(sdata.get("remarks") or ""),
        str(rf.get("remarks") or ""),
        str(rf.get("Other Information") or ""),
        str(rf.get("Group ID") or ""),
        str(rf.get("id_numbers") or ""),
        str(rf.get("cin") or rf.get("registration_no") or ""),
        str(rf.get("imo") or rf.get("IMO") or ""),
        str(rf.get("passport") or ""),
    ]
    blob = " ; ".join(c for c in chunks if c)

    # UN reference numbers are extracted ONLY from each record's own UN reference field
    # (never from remarks, Other Information, associated-with, or linked-party text).
    for un_k in ("un_reference_no", "UN Reference Number", "un_ref", "REFERENCE_NUMBER", "unitedNationId"):
        val = rf.get(un_k) or sdata.get(un_k)
        if val:
            matches = _UN_REF_RE.findall(str(val))
            if matches:
                for m in matches:
                    n = normalize_id(m)
                    if n:
                        ids["un_reference_no"].add(n)
            else:
                n = normalize_id(str(val))
                if n:
                    ids["un_reference_no"].add(n)

    for m in _CIN_RE.findall(blob):
        ids["cin"].add(m.upper())
        ids["registration_no"].add(m.upper())

    for cand in extract_candidate_identifiers(ent or {"remarks": blob, "raw_fields": rf}):
        norm = normalize_id(cand)
        if not norm:
            continue
        if re.fullmatch(r"\d{7}", norm) and ("imo" in blob.lower() or ent.get("entityType") == "vessel"):
            ids["imo"].add(norm)
        elif _CIN_RE.fullmatch(norm):
            ids["cin"].add(norm)
            ids["registration_no"].add(norm)
        elif len(norm) >= 6:
            ids["generic_id"].add(norm)

    # Explicit typed fields from raw_fields / sourceData
    for k_list, id_type in (
        (("imo", "IMO", "imo_number"), "imo"),
        (("passport", "Passport", "passport_no"), "passport"),
        (("national_id", "National ID"), "national_id"),
        (("registration_no", "cin", "CIN", "Registration Number"), "registration_no"),
        (("tail_number", "registration"), "tail_number"),
        (("msn", "MSN"), "msn"),
    ):
        for k in k_list:
            val = rf.get(k) or sdata.get(k)
            if val:
                n = normalize_id(str(val))
                if n:
                    ids[id_type].add(n)

    return {k: v for k, v in ids.items() if v}


def extract_record_merge_features(hit: Dict[str, Any], cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Extract normalized profile fields and merge evidence from a tiered hit."""
    cfg = cfg or load_profile_merge_config()
    ent = hit.get("entity") or {}
    sdata = ent.get("sourceData") or {}
    rf = ent.get("raw_fields") or hit.get("raw_fields") or {}
    src = str(hit.get("source_list") or ent.get("sourceList") or "").lower()
    sid = str(hit.get("source_id") or ent.get("sourceID") or "")
    primary_name = str(hit.get("primary_name") or ent.get("name") or hit.get("matched_name") or sid)
    matched_name = str(hit.get("matched_name") or primary_name)
    etype = str(hit.get("entity_type") or ent.get("entityType") or "organisation").lower()

    # Aliases & native-script names
    aliases_raw: List[str] = []
    for container in (ent.get("person"), ent.get("business"), ent.get("organization"), ent, sdata):
        if isinstance(container, dict):
            for ak in ("altNames", "aliases"):
                vals = container.get(ak)
                if isinstance(vals, list):
                    aliases_raw.extend(str(v) for v in vals if v)
    alias_meta = f"{rf.get('alt_types', '')} {rf.get('Alias strength', '')} {rf.get('alias_quality', '')}"
    alias_qual = _classify_alias_quality(alias_meta, cfg)

    aliases_grouped: Dict[str, List[Dict[str, str]]] = {"strong": [], "weak": [], "low_quality": []}
    native_script_names: List[Dict[str, str]] = []
    seen_alias: Set[str] = set()
    for an in aliases_raw:
        an_s = an.strip()
        if not an_s or an_s.casefold() in seen_alias:
            continue
        seen_alias.add(an_s.casefold())
        if _NON_LATIN_RE.search(an_s):
            native_script_names.append({"name": an_s, "source": _SOURCE_LABELS.get(src, src)})
        else:
            aliases_grouped[alias_qual].append({"name": an_s, "source": _SOURCE_LABELS.get(src, src), "quality": alias_qual})

    for orig_k in ("NAME_ORIGINAL_SCRIPT", "Name non-latin script", "orig_script_names"):
        ov = rf.get(orig_k) or ent.get(orig_k)
        if isinstance(ov, list):
            for item in ov:
                if item and str(item).strip():
                    native_script_names.append({"name": str(item).strip(), "source": _SOURCE_LABELS.get(src, src)})
        elif isinstance(ov, str) and ov.strip():
            native_script_names.append({"name": ov.strip(), "source": _SOURCE_LABELS.get(src, src)})

    # DOBs (strictly from official DOB fields, never listing/amendment/remark dates)
    dobs = _extract_record_dobs(rf, sdata, ent.get("person"))

    # Linked parties
    linked_parties: List[Dict[str, str]] = []
    remarks_blob = f"{sdata.get('remarks') or ''} {rf.get('remarks') or ''}"
    for lp in _LINKED_TO_RE.findall(remarks_blob):
        linked_parties.append({"name": lp.strip().rstrip("."), "relationship": "Linked To", "source": _SOURCE_LABELS.get(src, src)})
    for lk in ("linked_to", "associated_entities", "related_parties"):
        lv = rf.get(lk)
        if isinstance(lv, list):
            for item in lv:
                linked_parties.append({"name": str(item), "relationship": lk.replace("_", " ").title(), "source": _SOURCE_LABELS.get(src, src)})
        elif isinstance(lv, str) and lv.strip():
            linked_parties.append({"name": lv.strip(), "relationship": lk.replace("_", " ").title(), "source": _SOURCE_LABELS.get(src, src)})

    addresses = [str(a).strip() for a in (ent.get("addresses") or []) if str(a).strip()]
    for ak in ("address", "Address", "addresses"):
        av = rf.get(ak) or sdata.get(ak)
        if isinstance(av, str) and av.strip() and av.strip() not in addresses:
            addresses.append(av.strip())

    nationalities: List[str] = []
    for nk in ("nationality", "Nationality", "nationalities", "citizenship"):
        nv = rf.get(nk) or sdata.get(nk)
        if isinstance(nv, list):
            nationalities.extend(str(x) for x in nv if x)
        elif isinstance(nv, str) and nv.strip():
            nationalities.append(nv.strip())

    return {
        "source": src,
        "source_label": _SOURCE_LABELS.get(src, src.upper()),
        "source_id": sid,
        "primary_name": primary_name,
        "matched_name": matched_name,
        "norm_name": _norm_name(primary_name),
        "entity_type": etype,
        "strong_ids": _extract_strong_ids(hit),
        "dobs": dobs,
        "aliases_grouped": aliases_grouped,
        "native_script_names": native_script_names,
        "linked_parties": linked_parties,
        "addresses": addresses,
        "nationalities": nationalities,
        "program": str(hit.get("program") or rf.get("program") or rf.get("regime") or src),
        "listing_date": str(rf.get("listed_on") or rf.get("listing_date") or sdata.get("notification_date") or ""),
        "hit": hit,
    }


def _is_person_type(etype: str) -> bool:
    return (etype or "").strip().lower() == "person"


def _is_org_type(etype: str) -> bool:
    return (etype or "").strip().lower() in ("business", "organisation", "organization")


def _cluster_pair_conflicts(a: Dict[str, Any], b: Dict[str, Any], cfg: Dict[str, Any]) -> Optional[str]:
    """Return conflict reason if two records may never share a profile, else None."""
    # Consistency guard (a): two records with different own-UN reference numbers
    un_a = a["strong_ids"].get("un_reference_no", set())
    un_b = b["strong_ids"].get("un_reference_no", set())
    if un_a and un_b and not (un_a & un_b):
        return "conflicting_un_reference_no"

    # Consistency guard (b): a person and an organisation may never share a profile
    ta, tb = a.get("entity_type", ""), b.get("entity_type", "")
    if (_is_person_type(ta) and _is_org_type(tb)) or (_is_org_type(ta) and _is_person_type(tb)):
        return "mixed_person_and_organisation"

    rules = cfg.get("merge_rules") or {}
    if rules.get("split_on_conflicting_dob", True) and a["dobs"] and b["dobs"]:
        if not (a["dobs"] & b["dobs"]):
            return "conflicting_dob"

    if rules.get("split_on_conflicting_exclusive_ids", True):
        for ex_type in rules.get("exclusive_id_types", []):
            va = a["strong_ids"].get(ex_type, set())
            vb = b["strong_ids"].get(ex_type, set())
            if va and vb and not (va & vb):
                return f"conflicting_{ex_type}"

    return None


def _records_can_merge(a: Dict[str, Any], b: Dict[str, Any], cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return merge evidence dict if a and b share strong evidence without conflict, else None."""
    if a["source"] == b["source"] and a["source_id"] == b["source_id"]:
        return {"evidence_type": "same_record", "value": f"{a['source']}:{a['source_id']}"}

    # MHA: never merge with other lists; exact-name matches are surfaced via possibly_same_as
    if (a["source"].startswith("mha") or b["source"].startswith("mha")) and a["source"] != b["source"]:
        return None

    conflict_reason = _cluster_pair_conflicts(a, b, cfg)
    if conflict_reason is not None:
        if conflict_reason in ("conflicting_un_reference_no", "mixed_person_and_organisation"):
            logger.warning(
                "Consistency guard prevented merge (%s): %s:%s vs %s:%s",
                conflict_reason,
                a.get("source"), a.get("source_id"),
                b.get("source"), b.get("source_id"),
            )
        return None

    # 1. Shared strong identifier
    for id_type, vals_a in a["strong_ids"].items():
        vals_b = b["strong_ids"].get(id_type, set())
        shared = vals_a & vals_b
        if shared:
            return {"evidence_type": f"shared_{id_type}", "value": sorted(shared)[0]}

    # 2. Exact normalized name + matching DOB (person) or registration_no (entity)
    if a["norm_name"] and a["norm_name"] == b["norm_name"]:
        if a["dobs"] and b["dobs"] and (a["dobs"] & b["dobs"]):
            return {"evidence_type": "exact_name_plus_dob", "value": sorted(a["dobs"] & b["dobs"])[0]}
        reg_a = a["strong_ids"].get("registration_no", set())
        reg_b = b["strong_ids"].get("registration_no", set())
        if reg_a and reg_b and (reg_a & reg_b):
            return {"evidence_type": "exact_name_plus_reg_no", "value": sorted(reg_a & reg_b)[0]}

    # Never merge on name alone
    return None


def _match_strength_label(score: float) -> str:
    if score >= 0.98:
        return "Exact"
    if score >= 0.88:
        return "Strong"
    if score >= 0.75:
        return "Medium"
    return "Weak"


def _matched_name_type_label(hit: Dict[str, Any], feat: Dict[str, Any]) -> str:
    if hit.get("score_source") == "orig_script" or _NON_LATIN_RE.search(feat["matched_name"]):
        return "native script"
    if _norm_name(feat["matched_name"]) == feat["norm_name"]:
        return "primary"
    rf = (hit.get("entity") or {}).get("raw_fields") or {}
    if "weak" in f"{rf.get('alt_types', '')} {rf.get('Alias strength', '')}".lower():
        return "weak alias"
    return "alias"


def evaluate_secondary_identifiers(
    entered: Dict[str, str],
    features_list: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Compute Match / Partial / Conflict / Not available for DOB, nationality, ID, country."""
    held_dobs = {d for f in features_list for d in f.get("dobs", set())}
    held_nats = {_norm_name(n) for f in features_list for n in f.get("nationalities", []) if n}
    held_ids = {v for f in features_list for vals in f.get("strong_ids", {}).values() for v in vals}
    held_countries = {_norm_name(a) for f in features_list for a in f.get("addresses", []) if a} | held_nats

    panel: Dict[str, str] = {}
    entered_keys: List[str] = []

    q_dob = (entered.get("dob") or "").strip()
    if q_dob:
        entered_keys.append("dob")
        q_dobs = _extract_dobs(q_dob)
        if not held_dobs:
            panel["dob"] = "Not available"
        elif q_dobs & held_dobs:
            panel["dob"] = "Match" if q_dob in held_dobs else "Partial"
        else:
            panel["dob"] = "Conflict"
    else:
        panel["dob"] = "Not available"

    q_nat = _norm_name(entered.get("nationality") or "")
    if q_nat:
        entered_keys.append("nationality")
        if not held_nats:
            panel["nationality"] = "Not available"
        elif q_nat in held_nats:
            panel["nationality"] = "Match"
        elif any(q_nat in hn or hn in q_nat for hn in held_nats):
            panel["nationality"] = "Partial"
        else:
            panel["nationality"] = "Conflict"
    else:
        panel["nationality"] = "Not available"

    q_id = normalize_id(entered.get("id") or "")
    if q_id:
        entered_keys.append("id")
        if not held_ids:
            panel["id"] = "Not available"
        elif q_id in held_ids:
            panel["id"] = "Match"
        else:
            panel["id"] = "Conflict"
    else:
        panel["id"] = "Not available"

    q_country = _norm_name(entered.get("country") or "")
    if q_country:
        entered_keys.append("country")
        if not held_countries:
            panel["country"] = "Not available"
        elif q_country in held_countries or any(q_country in hc for hc in held_countries):
            panel["country"] = "Match"
        else:
            panel["country"] = "Conflict"
    else:
        panel["country"] = "Not available"

    all_entered_conflict = bool(entered_keys) and all(panel[k] == "Conflict" for k in entered_keys)
    return {
        "fields": panel,
        "all_entered_conflict": all_entered_conflict,
        "suggested_label": "Suggested: not a match (identifiers differ). Review required." if all_entered_conflict else "",
    }


def _get_profile_history_db(db_path: Optional[Path] = None) -> Path:
    if db_path is not None:
        return db_path
    return get_cache_dir() / "profile_history.db"


def _ensure_history_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path))
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS record_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            source_id TEXT NOT NULL,
            change_type TEXT NOT NULL,
            change_date TEXT NOT NULL,
            summary TEXT NOT NULL,
            details_json TEXT
        )
        """
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS profile_memberships (
            source TEXT NOT NULL,
            source_id TEXT NOT NULL,
            profile_id TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (source, source_id)
        )
        """
    )
    con.commit()
    return con


def record_history_event(
    source: str,
    source_id: str,
    change_type: str,
    summary: str,
    change_date: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
    db_path: Optional[Path] = None,
) -> None:
    """Append an immutable history entry (added, amended, removed, split)."""
    cdate = change_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    p = _get_profile_history_db(db_path)
    con = _ensure_history_db(p)
    try:
        con.execute(
            "INSERT INTO record_history (source, source_id, change_type, change_date, summary, details_json) VALUES (?, ?, ?, ?, ?, ?)",
            (source, source_id, change_type, cdate, summary, json.dumps(details or {}, ensure_ascii=False)),
        )
        con.commit()
    finally:
        con.close()


def get_record_history(
    records: Sequence[Tuple[str, str]],
    last_screened_at: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Fetch append-only history entries and change flags for a profile's records."""
    p = _get_profile_history_db(db_path)
    if not p.is_file() or not records:
        return {"events": [], "updated_since_last_screening": False, "removed_notices": []}
    con = _ensure_history_db(p)
    events: List[Dict[str, Any]] = []
    removed_notices: List[str] = []
    updated_since = False
    try:
        for src, sid in records:
            rows = con.execute(
                "SELECT change_type, change_date, summary, details_json FROM record_history WHERE source=? AND source_id=? ORDER BY id DESC",
                (src, sid),
            ).fetchall()
            for ctype, cdate, summary, djson in rows:
                events.append({
                    "source": src,
                    "source_label": _SOURCE_LABELS.get(src, src.upper()),
                    "source_id": sid,
                    "change_type": ctype,
                    "change_date": cdate,
                    "summary": summary,
                })
                if last_screened_at and cdate >= last_screened_at[:10]:
                    updated_since = True
                if ctype == "removed":
                    removed_notices.append(f"Previously listed on {_SOURCE_LABELS.get(src, src.upper())}, removed on {cdate}")
    finally:
        con.close()
    return {
        "events": events,
        "updated_since_last_screening": updated_since,
        "removed_notices": removed_notices,
    }


def categorize_ownership_link(pct: Optional[float], has_control: bool, check_date: str, counterparty: str) -> Dict[str, str]:
    """Categorize a user's ownership/control link for profile display (C2)."""
    if has_control and (pct is None or pct == 0):
        cat = "control"
    elif pct is None:
        cat = "ownership unknown"
    elif pct >= 50.0:
        cat = "majority owned (>=50%)"
    else:
        cat = "minority owned (<50%)"
    return {
        "category": cat,
        "counterparty": counterparty,
        "date": check_date,
        "label": f"from your ownership check of {check_date}, {counterparty}",
    }


def build_consolidated_profiles(
    results_by_list: Dict[str, Any],
    entered_identifiers: Optional[Dict[str, str]] = None,
    ownership_links: Optional[List[Dict[str, str]]] = None,
    last_screened_at: Optional[str] = None,
    history_db_path: Optional[Path] = None,
    cfg: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Group screening hits across lists into consolidated entity profiles (C1-C4).

    Per-list grades are never modified; this groups and enriches for display/reporting.
    """
    cfg = cfg or load_profile_merge_config()
    entered = entered_identifiers or {}

    # Collect all non-clear hits across lists
    features: List[Dict[str, Any]] = []
    for src, lres in (results_by_list or {}).items():
        if not isinstance(lres, dict):
            continue
        candidates = (lres.get("red_hits") or []) + (lres.get("orange_hits") or [])
        if not candidates and isinstance(lres.get("best_hit"), dict):
            bh = lres["best_hit"]
            if bh.get("tier") not in (None, "NO_MATCH", "CLEAR"):
                candidates = [bh]
        for h in candidates:
            features.append(extract_record_merge_features(h, cfg=cfg))

    if not features:
        return []

    # Sort deterministically so clustering and profile_id are 100% stable across refreshes
    features.sort(key=lambda f: (f["source"], f["source_id"]))

    # Connected-component clustering using strict merge rules
    n = len(features)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    merge_evidences: Dict[Tuple[int, int], Dict[str, Any]] = {}
    for i in range(n):
        for j in range(i + 1, n):
            ev = _records_can_merge(features[i], features[j], cfg)
            if ev is not None:
                ri, rj = find(i), find(j)
                if ri != rj:
                    # Verify no pairwise conflict across existing clusters before union
                    cluster_i = [k for k in range(n) if find(k) == ri]
                    cluster_j = [k for k in range(n) if find(k) == rj]
                    conflict_reason: Optional[str] = None
                    for ci in cluster_i:
                        for cj in cluster_j:
                            reason = _cluster_pair_conflicts(features[ci], features[cj], cfg)
                            if reason is not None:
                                conflict_reason = reason
                                break
                        if conflict_reason is not None:
                            break
                    if conflict_reason is None:
                        parent[rj] = ri
                        merge_evidences[(i, j)] = ev
                    else:
                        logger.warning(
                            "Consistency guard prevented merge (%s): %s:%s vs %s:%s",
                            conflict_reason,
                            features[i]["source"], features[i]["source_id"],
                            features[j]["source"], features[j]["source_id"],
                        )

    raw_clusters: Dict[int, List[int]] = defaultdict(list)
    for i in range(n):
        raw_clusters[find(i)].append(i)

    # Post-clustering consistency guard: split any cluster containing conflicting
    # own-UN reference numbers or mixed person/organisation records and log the split.
    clusters: Dict[int, List[int]] = {}
    for root_idx, idxs in raw_clusters.items():
        if len(idxs) <= 1:
            clusters[root_idx] = idxs
            continue
        sub_groups: List[List[int]] = []
        for idx in idxs:
            placed = False
            for grp in sub_groups:
                if all(_cluster_pair_conflicts(features[idx], features[g], cfg) is None for g in grp):
                    grp.append(idx)
                    placed = True
                    break
            if not placed:
                sub_groups.append([idx])
        if len(sub_groups) > 1:
            logger.warning(
                "Consistency guard split mixed cluster (%d records -> %d profiles)",
                len(idxs),
                len(sub_groups),
            )
        for grp in sub_groups:
            clusters[grp[0]] = grp

    # Check for automatic splits vs previously recorded profile memberships
    db_p = _get_profile_history_db(history_db_path)
    con = _ensure_history_db(db_p)
    profiles: List[Dict[str, Any]] = []
    try:
        for root_idx, member_idxs in clusters.items():
            members = [features[k] for k in member_idxs]
            rec_keys = sorted((m["source"], m["source_id"]) for m in members)
            ev_list = [
                ev for (i, j), ev in merge_evidences.items()
                if i in member_idxs and j in member_idxs
            ]
            # Stable deterministic profile ID
            if ev_list:
                canon_ev = sorted(f"{e['evidence_type']}:{e['value']}" for e in ev_list)[0]
                pid_seed = canon_ev
            else:
                pid_seed = "|".join(f"{s}:{sid}" for s, sid in rec_keys)
            profile_id = "PROF-" + hashlib.sha256(pid_seed.encode("utf-8")).hexdigest()[:12].upper()

            # Detect if any member was previously merged under a different profile_id (split event)
            prev_pids: Set[str] = set()
            for s, sid in rec_keys:
                row = con.execute(
                    "SELECT profile_id FROM profile_memberships WHERE source=? AND source_id=?",
                    (s, sid),
                ).fetchone()
                if row:
                    prev_pids.add(row[0])
                con.execute(
                    "INSERT OR REPLACE INTO profile_memberships (source, source_id, profile_id, updated_at) VALUES (?, ?, ?, ?)",
                    (s, sid, profile_id, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
                )
            if len(prev_pids) == 1 and len(members) == 1:
                old_pid = next(iter(prev_pids))
                if old_pid != profile_id:
                    logger.info("Profile auto-split detected for %s: %s -> %s", rec_keys[0], old_pid, profile_id)
                    con.execute(
                        "INSERT INTO record_history (source, source_id, change_type, change_date, summary, details_json) VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            rec_keys[0][0],
                            rec_keys[0][1],
                            "split",
                            datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                            f"Automatically split from {old_pid} due to changed or conflicting identifiers",
                            json.dumps({"old_profile_id": old_pid, "new_profile_id": profile_id}),
                        ),
                    )
            con.commit()

            # Highest grade across member hits (per-list grades remain unchanged)
            best_member = max(
                members,
                key=lambda m: (_TIER_RANK.get(str(m["hit"].get("tier") or ""), 0), float(m["hit"].get("score") or 0.0)),
            )
            per_list_grades: Dict[str, str] = {}
            listed_on: List[str] = []
            for m in members:
                lbl = m["source_label"]
                t = str(m["hit"].get("tier") or "NO_MATCH")
                prev_t = per_list_grades.get(lbl)
                if prev_t is None or _TIER_RANK.get(t, 0) > _TIER_RANK.get(prev_t, 0):
                    per_list_grades[lbl] = t
                if lbl not in listed_on:
                    listed_on.append(lbl)

            hist = get_record_history(rec_keys, last_screened_at=last_screened_at, db_path=db_p)
            id_support = evaluate_secondary_identifiers(entered, members)

            # Aggregate fields with source attribution
            all_aliases = {"strong": [], "weak": [], "low_quality": []}
            all_native: List[Dict[str, str]] = []
            all_linked: List[Dict[str, str]] = []
            all_ids: List[Dict[str, str]] = []
            all_addrs: List[Dict[str, str]] = []
            all_progs: List[Dict[str, str]] = []

            for m in members:
                for qk in ("strong", "weak", "low_quality"):
                    all_aliases[qk].extend(m["aliases_grouped"][qk])
                all_native.extend(m["native_script_names"])
                all_linked.extend(m["linked_parties"])
                for idt, vals in m["strong_ids"].items():
                    for v in sorted(vals):
                        all_ids.append({"type": idt, "value": v, "source": m["source_label"]})
                for a in m["addresses"]:
                    all_addrs.append({"address": a, "source": m["source_label"]})
                all_progs.append({"program": m["program"], "listing_date": m["listing_date"], "source": m["source_label"]})

            top_score = float(best_member["hit"].get("score") or 0.0)
            profiles.append({
                "profile_id": profile_id,
                "primary_name": best_member["primary_name"],
                "entity_type": best_member["entity_type"],
                "highest_tier": str(best_member["hit"].get("tier") or "NO_MATCH"),
                "top_score": top_score,
                "match_strength": _match_strength_label(top_score),
                "matched_name": best_member["matched_name"],
                "matched_name_type": _matched_name_type_label(best_member["hit"], best_member),
                "listed_on": listed_on,
                "listed_on_display": f"Listed on: {', '.join(listed_on)}",
                "per_list_grades": per_list_grades,
                "merge_evidence": ev_list,
                "records": [m["hit"] for m in members],
                "record_keys": rec_keys,
                "aliases": all_aliases,
                "native_script_names": all_native,
                "identifiers": all_ids,
                "dobs": sorted({d for m in members for d in m["dobs"]}),
                "nationalities": sorted({nat for m in members for nat in m["nationalities"]}),
                "addresses": all_addrs,
                "programmes": all_progs,
                "linked_parties": all_linked,
                "ownership_links": list(ownership_links or []),
                "history": hist["events"],
                "updated_since_last_screening": hist["updated_since_last_screening"],
                "removed_notices": hist["removed_notices"],
                "identifier_support": id_support,
                "possibly_same_as": [],
                "mha_possible_matches": [],
            })
    finally:
        con.close()

    # MHA: never merge on name; attach "possibly the same as <profile>" where exact name matches
    non_mha_by_norm: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for p in profiles:
        is_mha = any(str(s).lower().startswith("mha") for s, _ in p["record_keys"])
        if not is_mha:
            nn = _norm_name(p["primary_name"])
            if nn:
                non_mha_by_norm[nn].append(p)
            for ak in ("strong", "weak"):
                for a in p["aliases"].get(ak, []):
                    an = _norm_name(a.get("name") or "")
                    if an:
                        non_mha_by_norm[an].append(p)

    for p in profiles:
        is_mha = any(str(s).lower().startswith("mha") for s, _ in p["record_keys"])
        if not is_mha:
            continue
        p_norm = _norm_name(p["primary_name"])
        if not p_norm:
            continue
        seen_pids: Set[str] = set()
        for other in non_mha_by_norm.get(p_norm, []):
            opid = other["profile_id"]
            if opid == p["profile_id"] or opid in seen_pids:
                continue
            seen_pids.add(opid)
            p["possibly_same_as"].append({
                "profile_id": opid,
                "primary_name": other["primary_name"],
                "listed_on": other["listed_on"],
                "label": f"possibly the same as {opid} ({other['primary_name']})",
            })
            other["mha_possible_matches"].append({
                "profile_id": p["profile_id"],
                "primary_name": p["primary_name"],
                "listed_on": p["listed_on"],
                "label": f"possibly the same as {p['profile_id']} ({p['primary_name']})",
            })

    profiles.sort(key=lambda p: (_TIER_RANK.get(p["highest_tier"], 0), p["top_score"]), reverse=True)
    try:
        from modules.ftm.bridge import sync_consolidated_profiles_to_ftm
        sync_consolidated_profiles_to_ftm(profiles)
    except Exception as exc:
        logger.debug("Skipping FtM profile sync: %s", exc)
    return profiles


def check_address_matches(
    address_query: str,
    records_by_source: Dict[str, Sequence[Any]],
    cfg: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Optional address match check (C5): returns INFORMATION flags only, never above INFO."""
    cfg = cfg or load_profile_merge_config()
    if not cfg.get("address_match_enabled", True):
        return []
    q_norm = _norm_name(address_query or "")
    q_tokens = [t for t in q_norm.split() if len(t) >= 3]
    if len(q_tokens) < 2:
        return []

    flags: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    for src, recs in (records_by_source or {}).items():
        for rec in recs:
            raw_ent = getattr(rec, "raw_entity", None) or (rec if isinstance(rec, dict) else {})
            addrs = raw_ent.get("addresses") or []
            if isinstance(addrs, str):
                addrs = [addrs]
            rf = raw_ent.get("raw_fields") or {}
            if rf.get("addresses"):
                addrs = list(addrs) + [str(rf.get("addresses"))]
            name = getattr(rec, "name", None) or raw_ent.get("name") or ""
            sid = getattr(rec, "source_id", None) or raw_ent.get("sourceID") or ""
            for a in addrs:
                a_norm = _norm_name(str(a))
                if not a_norm:
                    continue
                if q_norm == a_norm or all(t in a_norm for t in q_tokens):
                    key = f"{src}:{sid}"
                    if key not in seen:
                        seen.add(key)
                        flags.append({
                            "tier": "INFORMATION",
                            "source_list": src,
                            "source_id": sid,
                            "entity_name": name,
                            "matched_address": str(a),
                            "message": f"Shares an address with {name}",
                        })
                    break
    return flags[:10]
