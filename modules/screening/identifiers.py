"""
Identifier Matching, Corroboration & Conflict Engine (T11 Part H).
Handles:
- Exact ID/passport/IMO matching (id_match -> 🔴)
- IMO check-digit validation
- Corroboration upgrade (🟠 + DOB + Nat -> 🔴 name_dob_nat_match)
- Controlled conflict downgrades (1 conflict -> 🟠; 2 conflicts -> 🟠 / ℹ️)
- Never hides matches, never returns NO_MATCH if hit exists
"""

from pathlib import Path
import logging
import re
from typing import Any, Dict, List, Optional, Set, Tuple
import yaml

from modules.screening.tiering import (
    TIER_POTENTIAL_MATCH,
    TIER_POSSIBLE_MATCH,
    TIER_BELOW_THRESHOLD,
    TIER_NO_MATCH,
)

CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "identifier_rules.yaml"

_IDENTIFIER_RULES_CACHE: Optional[Dict[str, Any]] = None


def load_identifier_rules(force_reload: bool = False) -> Dict[str, Any]:
    """Load identifier, corroboration, conflict, and IMO rules from config/identifier_rules.yaml."""
    global _IDENTIFIER_RULES_CACHE
    if _IDENTIFIER_RULES_CACHE is not None and not force_reload:
        return _IDENTIFIER_RULES_CACHE
    try:
        if CONFIG_PATH.is_file():
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                _IDENTIFIER_RULES_CACHE = yaml.safe_load(f) or {}
                return _IDENTIFIER_RULES_CACHE
    except (OSError, yaml.YAMLError) as exc:
        logging.getLogger(__name__).debug("Identifier rules load fallback: %s", exc)
    _IDENTIFIER_RULES_CACHE = {}
    return _IDENTIFIER_RULES_CACHE


from modules.common.patterns import REGISTERED_TAIL_PREFIXES, TAIL_NUMBER_RE

ISO3166_ALIASES: Dict[str, str] = {
    "ae": "AE", "are": "AE", "uae": "AE", "united arab emirates": "AE", "emirati": "AE",
    "us": "US", "usa": "US", "united states": "US", "united states of america": "US", "american": "US",
    "gb": "GB", "gbr": "GB", "uk": "GB", "united kingdom": "GB", "great britain": "GB", "british": "GB",
    "ru": "RU", "rus": "RU", "russia": "RU", "russian federation": "RU", "russian": "RU",
    "by": "BY", "blr": "BY", "belarus": "BY", "belarusian": "BY",
    "ir": "IR", "irn": "IR", "iran": "IR", "islamic republic of iran": "IR", "iranian": "IR",
    "sy": "SY", "syr": "SY", "syria": "SY", "syrian arab republic": "SY", "syrian": "SY",
    "kp": "KP", "prk": "KP", "north korea": "KP", "dprk": "KP", "democratic people's republic of korea": "KP",
    "cu": "CU", "cub": "CU", "cuba": "CU", "cuban": "CU",
    "cn": "CN", "chn": "CN", "china": "CN", "people's republic of china": "CN", "chinese": "CN",
    "in": "IN", "ind": "IN", "india": "IN", "indian": "IN",
    "pk": "PK", "pak": "PK", "pakistan": "PK", "pakistani": "PK",
    "af": "AF", "afg": "AF", "afghanistan": "AF", "afghan": "AF",
    "iq": "IQ", "irq": "IQ", "iraq": "IQ", "iraqi": "IQ",
    "ye": "YE", "yem": "YE", "yemen": "YE", "yemeni": "YE",
    "ly": "LY", "lby": "LY", "libya": "LY", "libyan": "LY",
    "sd": "SD", "sdn": "SD", "sudan": "SD", "sudanese": "SD",
    "so": "SO", "som": "SO", "somalia": "SO", "somali": "SO",
    "mm": "MM", "mmr": "MM", "myanmar": "MM", "burma": "MM", "burmese": "MM",
    "ve": "VE", "ven": "VE", "venezuela": "VE", "venezuelan": "VE",
    "tr": "TR", "tur": "TR", "turkey": "TR", "turkiye": "TR", "türkiye": "TR", "turkish": "TR",
    "sa": "SA", "sau": "SA", "saudi arabia": "SA", "saudi": "SA",
    "qa": "QA", "qat": "QA", "qatar": "QA", "qatari": "QA",
    "eg": "EG", "egy": "EG", "egypt": "EG", "egyptian": "EG",
    "lb": "LB", "lbn": "LB", "lebanon": "LB", "lebanese": "LB",
    "ua": "UA", "ukr": "UA", "ukraine": "UA", "ukrainian": "UA",
    "de": "DE", "deu": "DE", "germany": "DE", "german": "DE",
    "fr": "FR", "fra": "FR", "france": "FR", "french": "FR",
    "ch": "CH", "che": "CH", "switzerland": "CH", "swiss": "CH",
    "sg": "SG", "sgp": "SG", "singapore": "SG", "singaporean": "SG",
    "cy": "CY", "cyp": "CY", "cyprus": "CY", "cypriot": "CY",
}


def normalize_iso3166_nationality(val: str) -> str:
    """Normalize a nationality/citizenship string to ISO-3166 alpha-2 where known."""
    cleaned = re.sub(r"[^\w\s]", " ", str(val or "").strip().lower())
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        return ""
    if cleaned in ISO3166_ALIASES:
        return ISO3166_ALIASES[cleaned]
    return cleaned


def _parse_dob_parts(raw: str) -> Tuple[Optional[str], Optional[int], bool]:
    """Return (normalized_full_ymd_or_None, year_or_None, is_year_only_or_circa)."""
    s = str(raw or "").strip()
    if not s:
        return None, None, False
    is_circa = bool(re.search(r"\b(circa|ca?\.?|approx\.?)\b", s, re.IGNORECASE))
    m_ymd = re.search(r"\b(19\d\d|20\d\d)[-/](\d{1,2})[-/](\d{1,2})\b", s)
    if m_ymd:
        full = f"{m_ymd.group(1)}-{int(m_ymd.group(2)):02d}-{int(m_ymd.group(3)):02d}"
        return full, int(m_ymd.group(1)), is_circa
    m_dmy = re.search(r"\b(\d{1,2})[-/](\d{1,2})[-/](19\d\d|20\d\d)\b", s)
    if m_dmy:
        full = f"{m_dmy.group(3)}-{int(m_dmy.group(2)):02d}-{int(m_dmy.group(1)):02d}"
        return full, int(m_dmy.group(3)), is_circa
    m_yr = re.search(r"\b(19\d\d|20\d\d)\b", s)
    if m_yr:
        return None, int(m_yr.group(1)), True
    return None, None, False


IMO_INVALID_MSG = "This IMO number isn't valid (check digit doesn't match). Please check it."
IMO_LOG_NOTE = "IMO not valid: not used"


def validate_imo(imo_input: str) -> Tuple[bool, Optional[str]]:
    """
    Validate an IMO ship identification number according to SOLAS regulation XI-1/3.
    Loads format_regex and check_digit_weights from config/identifier_rules.yaml.
    """
    if not imo_input:
        return False, "Empty IMO input"
    rules = load_identifier_rules()
    imo_cfg = rules.get("imo_validation", {})
    fmt_re = imo_cfg.get("format_regex", r"^(?:IMO)?\s*(\d{7})$")
    weights = imo_cfg.get("check_digit_weights", [7, 6, 5, 4, 3, 2])

    compact = re.sub(r"[\s\-:]+", "", str(imo_input).strip())
    m = re.match(fmt_re, compact, re.IGNORECASE)
    if m:
        clean = m.group(1)
    else:
        clean = re.sub(r"[^0-9]", "", compact)
    if len(clean) != 7:
        return False, f"IMO must have 7 digits (got {len(clean)})"

    digits = [int(c) for c in clean]
    calc_sum = sum(d * w for d, w in zip(digits[:6], weights))
    expected_check = calc_sum % 10

    if digits[6] != expected_check:
        return False, f"Invalid IMO check digit: expected {expected_check}, got {digits[6]}"
    return True, f"IMO {clean}"


def looks_like_imo_input(val: str) -> bool:
    """Return True if a free-text identifier input is clearly an IMO (e.g. 'IMO 9239458' or 'IMO923945')."""
    return bool(re.match(r"^\s*IMO[\s\-:]*\d+\s*$", str(val or ""), re.IGNORECASE))


def _imo_exists_on_loaded_lists(digits_7: str) -> bool:
    """Return True if a 7-digit IMO appears in any loaded sanctions list."""
    try:
        from modules.engine_client.client import get_python_engine
        eng = get_python_engine()
        for id_map in (eng.id_index_by_source or {}).values():
            if digits_7 in id_map or f"imo{digits_7}" in id_map or f"imo {digits_7}" in id_map:
                return True
    except Exception:
        pass
    return False


def validate_and_normalize_imo(imo_input: str) -> Tuple[bool, Optional[str], Optional[str]]:
    """
    Validate IMO via validate_imo and normalize to 7 digits.
    If check digit fails but the 7-digit number appears on a sanctions list, allow searching
    with a warning message.
    """
    ok, res = validate_imo(imo_input)
    if ok and res:
        digits_7 = re.sub(r"[^0-9]", "", res)
        return True, digits_7, None

    cleaned = re.sub(r"(?i)^\s*IMO[\s\-:]*", "", str(imo_input or "").strip())
    digits_only = re.sub(r"\s+", "", cleaned)
    if re.fullmatch(r"\d{7}", digits_only) and _imo_exists_on_loaded_lists(digits_only):
        return True, digits_only, "IMO check digit does not match; searching anyway because this number appears on a sanctions list"
    return False, None, IMO_INVALID_MSG


def extract_candidate_identifiers(entity: Dict[str, Any]) -> Set[str]:
    """Extract all normalized searchable identifiers from an entity record."""
    ids: Set[str] = set()
    if not entity:
        return ids

    # 1. Source ID
    sid = str(entity.get("sourceID") or entity.get("id") or entity.get("authority_id") or "").strip().lower()
    if sid:
        ids.add(sid)
        ids.add(sid.replace("-", "").replace("_", ""))

    # 2. Identifications list (passports, national IDs, tax IDs)
    identifications = entity.get("identifications") or []
    for item in identifications:
        if isinstance(item, dict):
            num = str(item.get("number") or item.get("idNumber") or item.get("id") or "").strip().lower()
            if num:
                ids.add(num)
                ids.add(re.sub(r"[^a-z0-9]", "", num))
        elif isinstance(item, str):
            s = item.strip().lower()
            if s:
                ids.add(s)
                ids.add(re.sub(r"[^a-z0-9]", "", s))

    # 3. SourceData identifiers
    sd = entity.get("sourceData") or {}
    if isinstance(sd, dict):
        for field in ["id", "idNumber", "passportNumber", "taxId", "vesselRegistration", "imoNumber"]:
            val = str(sd.get(field) or "").strip().lower()
            if val:
                ids.add(val)
                ids.add(re.sub(r"[^a-z0-9]", "", val))

    # 4. Remarks text search for IMO, tail, MSN
    remarks = str(sd.get("remarks") or entity.get("remarks") or "")
    if remarks:
        for imo in re.findall(r"(?i)\bIMO\s*[:#-]?\s*(\d{7})\b", remarks):
            ids.add(f"imo {imo}".lower())
            ids.add(imo.lower())
        for prefix, suffix in TAIL_NUMBER_RE.findall(remarks):
            if any(ch.isdigit() for ch in suffix) or len(prefix) <= 2:
                tail = f"{prefix}-{suffix}"
                ids.add(tail.lower())
                ids.add(tail.lower().replace("-", ""))
        for msn in re.findall(r"(?i)\b(?:MSN|serial\s*(?:no|number)?)\s*[:#-]?\s*(\d+)\b", remarks):
            ids.add(msn.lower())
        from modules.engine.loader import REMARKS_ID_REGEX
        for seg in re.split(r"[;\n\r]+", remarks):
            for raw_id in REMARKS_ID_REGEX.findall(seg):
                val = raw_id.strip().lower()
                if val and any(ch.isdigit() for ch in val):
                    ids.add(val)
                    alnum = re.sub(r"[^a-z0-9]", "", val)
                    if len(alnum) >= 4:
                        ids.add(alnum)

    # 5. Aircraft / Vessel direct fields
    for field in ["current_tail_number", "previous_tail_number", "msn", "aoc_number"]:
        v = str(entity.get(field) or "").strip().lower()
        if v:
            ids.add(v)
            ids.add(v.replace("-", ""))

    return ids


def match_identifiers(query_ids: List[str], entity: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
    """Check if any query identifier exactly matches candidate identifiers."""
    if not query_ids or not entity:
        return False, None

    cand_ids = extract_candidate_identifiers(entity)
    for q in query_ids:
        q_norm = str(q).strip().lower()
        q_clean = re.sub(r"[^a-z0-9]", "", q_norm)
        if not q_clean:
            continue
        if q_norm in cand_ids or q_clean in cand_ids:
            return True, q.strip()
    return False, None


def assess_corroboration(
    entity: Dict[str, Any],
    dob: Optional[str] = None,
    yob: Optional[str] = None,
    nationality: Optional[str] = None,
    identifiers: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Evaluate corroborate factors and conflict status against candidate record.
    Returns dictionary with:
    - dob_status: 'MATCH' | 'CONFLICT' | 'UNKNOWN'
    - nat_status: 'MATCH' | 'CONFLICT' | 'UNKNOWN'
    - id_status: 'MATCH' | 'UNKNOWN'
    - matched_id: str or None
    - conflict_count: int
    - corroboration_upgrade: bool (True when both full DOB and Nationality match)
    """
    res = {
        "dob_status": "UNKNOWN",
        "nat_status": "UNKNOWN",
        "id_status": "UNKNOWN",
        "matched_id": None,
        "conflict_count": 0,
        "corroboration_upgrade": False,
    }

    # 1. Identifier Check
    if identifiers:
        id_matched, matched_val = match_identifiers(identifiers, entity)
        if id_matched:
            res["id_status"] = "MATCH"
            res["matched_id"] = matched_val

    # 2. DOB Check (full-date mismatch or >2-year difference on year-only/circa data)
    target_dob_full, target_year, target_year_only = _parse_dob_parts(dob or "")
    if not target_year and yob:
        _, target_year, target_year_only = _parse_dob_parts(str(yob))
        target_year_only = True

    person = entity.get("person") or {}
    sd = entity.get("sourceData") or {}

    cand_dates: List[str] = []
    if person.get("birthDate"):
        cand_dates.append(str(person.get("birthDate")))
    if isinstance(sd, dict):
        if sd.get("DOB"):
            cand_dates.append(str(sd.get("DOB")))
        for bd in sd.get("birthDates") or []:
            cand_dates.append(str(bd))
        for by in sd.get("birthYears") or []:
            cand_dates.append(str(by))

    if target_year or target_dob_full:
        if not cand_dates:
            res["dob_status"] = "UNKNOWN"
        else:
            parsed_cands = [_parse_dob_parts(cd) for cd in cand_dates]
            parsed_cands = [pc for pc in parsed_cands if pc[0] or pc[1]]
            if not parsed_cands:
                res["dob_status"] = "UNKNOWN"
            else:
                exact_full_hit = any(
                    target_dob_full and c_full == target_dob_full
                    for c_full, _, _ in parsed_cands
                )
                exact_year_hit = any(
                    target_year and c_yr == target_year and (target_year_only or c_yr_only)
                    for _, c_yr, c_yr_only in parsed_cands
                )
                within_tolerance = any(
                    target_year and c_yr is not None and abs(c_yr - target_year) <= 2
                    and (target_year_only or c_yr_only)
                    for _, c_yr, c_yr_only in parsed_cands
                )
                if exact_full_hit or exact_year_hit:
                    res["dob_status"] = "MATCH"
                elif within_tolerance:
                    res["dob_status"] = "UNKNOWN"
                else:
                    res["dob_status"] = "CONFLICT"
                    res["conflict_count"] += 1

    # 3. Nationality Check (ONLY nationality and citizenship fields; ISO-3166 normalised)
    if nationality:
        user_nat_norm = normalize_iso3166_nationality(nationality)
        cand_nats: List[str] = []
        for n in person.get("nationalities") or []:
            cand_nats.append(str(n))
        for n in entity.get("nationalities") or []:
            cand_nats.append(str(n))
        for c in entity.get("citizenships") or []:
            cand_nats.append(str(c))
        if isinstance(sd, dict):
            for field in ["Nationality", "Citizenship", "nationalities", "citizenships"]:
                val = sd.get(field)
                if isinstance(val, list):
                    cand_nats.extend(str(v) for v in val if v)
                elif val:
                    cand_nats.append(str(val))

        cand_norms = [normalize_iso3166_nationality(cn) for cn in cand_nats if str(cn).strip()]
        cand_norms = [cn for cn in cand_norms if cn]
        if not cand_norms:
            res["nat_status"] = "UNKNOWN"
        else:
            nat_match = any(
                user_nat_norm == cn or (len(user_nat_norm) > 2 and len(cn) > 2 and (user_nat_norm in cn or cn in user_nat_norm))
                for cn in cand_norms
            )
            if nat_match:
                res["nat_status"] = "MATCH"
            else:
                res["nat_status"] = "CONFLICT"
                res["conflict_count"] += 1

    # 4. Corroboration Upgrade Check
    # Triggers upgrade when both DOB and Nationality match
    if res["dob_status"] == "MATCH" and res["nat_status"] == "MATCH":
        res["corroboration_upgrade"] = True

    return res


def apply_identifier_and_conflict_rules(
    current_tier: str,
    current_reason: str,
    corroboration: Dict[str, Any],
) -> Tuple[str, str]:
    """
    Apply tier rules based on corroborated identifiers and conflicts.
    - Exact ID match -> 🔴 id_match
    - 🟠 + DOB + Nat match -> 🔴 name_dob_nat_match
    - 1 conflict: 🔴 -> 🟠 conflict_downgrade_1
    - 2 conflicts: 🔴 -> 🟠 conflict_downgrade_2; 🟠 -> ℹ️ conflict_downgrade_2
    - Never returns NO_MATCH if a candidate was matched.
    """
    rules = load_identifier_rules().get("rules", {})
    exact_reason = rules.get("exact_id_match", {}).get("reason", "id_match")
    upg_cfg = rules.get("corroboration_upgrade", {})
    upg_trigger = upg_cfg.get("trigger_tier", TIER_POSSIBLE_MATCH)
    upg_target = upg_cfg.get("target_tier", TIER_POTENTIAL_MATCH)
    upg_reason = upg_cfg.get("reason", "name_dob_nat_match")
    conf_cfg = rules.get("conflict_downgrades", {})
    c1_reason = conf_cfg.get("single_conflict", {}).get("reason", "conflict_downgrade_1")
    c2_reason = conf_cfg.get("double_conflict", {}).get("reason", "conflict_downgrade_2")

    # 1. Exact ID Match (Highest precedence)
    if corroboration.get("id_status") == "MATCH":
        return TIER_POTENTIAL_MATCH, exact_reason

    # 2. Corroboration Upgrade (🟠 -> 🔴)
    if current_tier == upg_trigger and corroboration.get("corroboration_upgrade"):
        return upg_target, upg_reason

    # 3. Controlled Conflict Downgrades
    conflicts = corroboration.get("conflict_count", 0)
    if conflicts == 1:
        if current_tier == TIER_POTENTIAL_MATCH:
            return TIER_POSSIBLE_MATCH, c1_reason
    elif conflicts >= 2:
        if current_tier == TIER_POTENTIAL_MATCH:
            return TIER_POSSIBLE_MATCH, c2_reason
        elif current_tier == TIER_POSSIBLE_MATCH:
            return TIER_BELOW_THRESHOLD, c2_reason

    return current_tier, current_reason
