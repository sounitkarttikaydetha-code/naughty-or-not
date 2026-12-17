"""
Match Tiering Layer (v2)
Performs candidate retrieval from Screening Engine (minMatch=0.60), alias splitting,
weak word filtering, two-way core-name equivalence, person-specific validation,
secondary identifier conflict checks, and multi-tier categorization.
"""

import csv
import difflib
from functools import lru_cache
import logging
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)


from modules.screening.config import (
    ALIAS_SPLIT_DELIMITERS,
    CANDIDATE_MIN_MATCH,
    DISPLAY_MIN_MATCH,
    DISPLAY_LIMIT,
    COMPANY_TYPE_WORDS,
    ENABLE_COUNTRY_WORDS_GUARD,
    COUNTRY_WORDS,
    CURATED_NAME_VARIANTS,
    FUZZY_WORD_MIN_LEN,
    FUZZY_WORD_MIN_SIMILARITY,
    MIN_DISTINCTIVE_WORD_LEN,
    NAME_VARIANTS,
    PHONETIC_ENABLED,
    POSSIBLE_MATCH_THRESHOLD,
    POTENTIAL_MATCH_THRESHOLD,
    SECTOR_WORDS,
    WEAK_WORDS,
    KNOWN_CITIES as CONFIG_KNOWN_CITIES,
)
import metaphone
from modules.engine_client.client import ScreeningClient
from modules.engine.name_prep import get_transliteration

# Tier Constants
TIER_POTENTIAL_MATCH = "POTENTIAL_MATCH"            # 🔴
TIER_POSSIBLE_MATCH = "POSSIBLE_MATCH_REVIEW"       # 🟠
TIER_BELOW_THRESHOLD = "BELOW_THRESHOLD"            # ℹ️
TIER_NO_MATCH = "NO_MATCH"                          # ✅
TIER_NOT_CHECKED = "NOT_CHECKED"                    # ⚪

SOURCE_LISTS = ["us_ofac", "us_csl", "uk_csl", "eu_csl", "un_csl"]

KNOWN_CITIES = set(CONFIG_KNOWN_CITIES)



from modules.common.alias_splitter import (
    is_ignorable_bracket,
    split_alias_parts,
    normalize_name,
)



def extract_all_aliases(entity: Dict[str, Any]) -> List[str]:
    """
    Extract all raw aliases across schemas and expand them using alias splitting.
    """
    raw_names: List[str] = []

    # Primary Name
    pname = entity.get("name")
    if pname:
        raw_names.append(pname)

    # Business altNames
    bus = entity.get("business") or {}
    for a in bus.get("altNames") or []:
        if a and a not in raw_names:
            raw_names.append(a)

    # Person altNames
    person = entity.get("person") or {}
    for a in person.get("altNames") or []:
        if a and a not in raw_names:
            raw_names.append(a)

    # sourceData fields (UK CSL, EU CSL, US OFAC)
    sd = entity.get("sourceData") or {}
    if isinstance(sd, dict):
        for field in ["Names", "nameAliasWholeNames"]:
            for a in sd.get(field) or []:
                if a and a not in raw_names:
                    raw_names.append(a)

        sdn_name = sd.get("sdnName")
        if sdn_name and sdn_name not in raw_names:
            raw_names.append(sdn_name)

        # Remarks (often contain a.k.a. '...')
        remarks = sd.get("remarks") or ""
        if remarks:
            aka_matches = re.findall(r"a\.k\.a\.\s*['\"]([^'\"]+)['\"]", remarks, re.IGNORECASE)
            for aka in aka_matches:
                if aka and aka not in raw_names:
                    raw_names.append(aka)

    # Expand every raw name through alias splitting
    expanded_aliases: List[str] = []
    for name in raw_names:
        parts = split_alias_parts(name)
        for part in parts:
            if part and part not in expanded_aliases:
                expanded_aliases.append(part)

    return expanded_aliases if expanded_aliases else ([pname] if pname else [])




def _is_adjacent_transposition(w1: str, w2: str) -> bool:
    """Return True if w1 and w2 (>= 5 chars) differ solely by one adjacent letter swap."""
    l1, l2 = len(w1), len(w2)
    if l1 != l2 or l1 < FUZZY_WORD_MIN_LEN or w1 == w2:
        return False
    diffs = [i for i in range(l1) if w1[i] != w2[i]]
    if len(diffs) == 2 and diffs[1] == diffs[0] + 1:
        i, j = diffs
        return w1[i] == w2[j] and w1[j] == w2[i]
    return False


@lru_cache(maxsize=32768)
def is_fuzzy_word_pair(w1: str, w2: str) -> bool:
    """Check if two words are a fuzzy match: >= 5 chars each and >= 90% similarity (or 1 adjacent transposition)."""
    l1, l2 = len(w1), len(w2)
    if l1 < FUZZY_WORD_MIN_LEN or l2 < FUZZY_WORD_MIN_LEN:
        return False
    if _is_adjacent_transposition(w1, w2):
        return True
    # Exact mathematical upper bound on SequenceMatcher.ratio: 2*min/(l1+l2) < threshold
    if 2 * min(l1, l2) < FUZZY_WORD_MIN_SIMILARITY * (l1 + l2):
        return False
    # Stem differences (e.g. siberia vs siberian) are not fuzzy misspellings
    if w1 + "n" == w2 or w2 + "n" == w1:
        return False
    sm = difflib.SequenceMatcher(None, w1, w2)
    if sm.real_quick_ratio() < FUZZY_WORD_MIN_SIMILARITY or sm.quick_ratio() < FUZZY_WORD_MIN_SIMILARITY:
        return False
    return sm.ratio() >= FUZZY_WORD_MIN_SIMILARITY


_WEAK_SET: Set[str] = {w.lower() for w in WEAK_WORDS}
_SECTOR_SET: Set[str] = {w.lower() for w in SECTOR_WORDS}
_COUNTRY_SET: Set[str] = {w.lower() for w in COUNTRY_WORDS}
_EFFECTIVE_WEAK: Set[str] = _WEAK_SET | _COUNTRY_SET
_COMPANY_WORDS_NORM: Set[str] = {w.lower() for phrase in COMPANY_TYPE_WORDS for w in re.findall(r"\w+", phrase)}
_EFFECTIVE_WEAK_ALL: Set[str] = _EFFECTIVE_WEAK | _COMPANY_WORDS_NORM | _SECTOR_SET
_WORD_RE = re.compile(r"\w+")
_ALNUM_RE = re.compile(r"\b[A-Za-z0-9]+\b")


def check_core_name_match(
    q_words: List[str],
    c_words: List[str],
    is_person: bool = False,
) -> Tuple[bool, str]:
    """
    Check core-name equivalence between query tokens and candidate tokens.
    Treats country words as weak words: a core-name pass (forward or reverse)
    is blocked if every shared word is weak or a country word.
    Fuzzy word matching (>=5 chars, >=90% similarity) returns 'core_name_fuzzy'.
    Returns (is_match, match_type):
      match_type in ["core_name_equal", "core_name", "core_name_forward", "core_name_reverse", "partial_name_person", "core_name_fuzzy", ""]
    """
    if not q_words or not c_words:
        return False, ""

    q_set = set(q_words)
    c_set = set(c_words)
    effective_weak = _EFFECTIVE_WEAK

    # Rule 2 / A core-name pass is blocked if EVERY shared word is weak or a country word
    shared = q_set & c_set
    shared_has_distinctive = bool(shared and not shared.issubset(effective_weak))

    # Exact equality (ignoring word order)
    if q_set == c_set:
        if shared_has_distinctive:
            return True, "core_name_equal"

    # Forward subset check: q_set is subset of c_set (candidate has extra words)
    # Weak/country words that appear in the listed name but not in the query do not block a pass.
    if q_set.issubset(c_set) and shared_has_distinctive:
        if is_person:
            return True, "partial_name_person"
        else:
            extra_cand_words = c_set - q_set
            if extra_cand_words.issubset(effective_weak):
                return True, "core_name"

    # Reverse subset check: c_set is subset of q_set
    if c_set.issubset(q_set):
        # Candidate core must have at least 1 distinctive word of 4 or more chars
        distinctive_candidate_words = [
            w for w in c_set if len(w) >= MIN_DISTINCTIVE_WORD_LEN and w not in effective_weak
        ]
        if distinctive_candidate_words:
            if is_person:
                return True, "partial_name_person"
            else:
                return True, "core_name_reverse"

    # Fuzzy word matching: words >= 5 chars with >= 85% similarity
    # Forward fuzzy: match all q_words to c_words
    matched_c = set()
    matched_q = set()
    has_fuzzy = False
    for q in q_words:
        if q in c_set and q not in matched_c:
            matched_q.add(q)
            matched_c.add(q)
    for q in q_words:
        if q not in matched_q:
            for c in c_words:
                if c not in matched_c and is_fuzzy_word_pair(q, c):
                    matched_q.add(q)
                    matched_c.add(c)
                    has_fuzzy = True
                    break
    if has_fuzzy and matched_q == q_set:
        extra = c_set - matched_c
        if extra.issubset(effective_weak) or is_person:
            distinctive = [w for w in matched_c if len(w) >= MIN_DISTINCTIVE_WORD_LEN and w not in effective_weak]
            if distinctive:
                return True, "core_name_fuzzy"

    # Reverse fuzzy: match all c_words to q_words
    matched_c2 = set()
    matched_q2 = set()
    has_fuzzy2 = False
    for c in c_words:
        if c in q_set and c not in matched_q2:
            matched_c2.add(c)
            matched_q2.add(c)
    for c in c_words:
        if c not in matched_c2:
            for q in q_words:
                if q not in matched_q2 and is_fuzzy_word_pair(c, q):
                    matched_c2.add(c)
                    matched_q2.add(q)
                    has_fuzzy2 = True
                    break
    if has_fuzzy2 and matched_c2 == c_set:
        distinctive = [w for w in c_set if len(w) >= MIN_DISTINCTIVE_WORD_LEN and w not in effective_weak]
        if distinctive:
            return True, "core_name_fuzzy"

    return False, ""



def check_secondary_identifier_conflict(
    entity: Dict[str, Any],
    dob: Optional[str] = None,
    yob: Optional[str] = None,
    nationality: Optional[str] = None,
) -> bool:
    """
    Check if user-provided DOB/YOB or nationality conflicts with candidate data.
    Missing candidate data never conflicts.
    Returns True if there is a CLEAR conflict.
    """
    person = entity.get("person") or {}
    sd = entity.get("sourceData") or {}

    # 1. DOB / Year of Birth check
    target_year = None
    if yob:
        target_year = str(yob).strip()
    elif dob:
        m = re.search(r"\b(19\d\d|20\d\d)\b", str(dob))
        if m:
            target_year = m.group(1)

    if target_year:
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

        cand_years = set()
        for cd in cand_dates:
            matches = re.findall(r"\b(19\d\d|20\d\d)\b", cd)
            for yr in matches:
                cand_years.add(yr)

        if cand_years and target_year not in cand_years:
            return True

    # 2. Nationality check
    if nationality:
        user_nat = nationality.strip().lower()
        cand_nats: List[str] = []
        if person.get("placeOfBirth"):
            cand_nats.append(str(person.get("placeOfBirth")).lower())
        if isinstance(sd, dict):
            for field in ["Nationality", "CountryOfBirth"]:
                val = sd.get(field)
                if val:
                    cand_nats.append(str(val).lower())
            for c in sd.get("addressCountryDescriptions") or []:
                cand_nats.append(str(c).lower())

        if cand_nats:
            # Check if any candidate country string contains or matches user nationality
            match_found = any(user_nat in cn or cn in user_nat for cn in cand_nats)
            if not match_found:
                return True

    return False


def extract_program_info(entity: Dict[str, Any]) -> str:
    """Extract sanctions programme or sub-list (e.g. 'Denied Persons List')."""
    sd = entity.get("sourceData") or {}
    if not isinstance(sd, dict):
        sd = {}

    # US CSL source or programs
    csl_source = sd.get("Source")
    if csl_source:
        return csl_source

    # UK CSL Regime
    regime = sd.get("Regime")
    if regime:
        return regime

    # OFAC programs
    sinfo = entity.get("sanctionsInfo") or {}
    if isinstance(sinfo, dict) and sinfo.get("programs"):
        return ", ".join(sinfo.get("programs"))

    if sd.get("program"):
        prog = sd.get("program")
        return ", ".join(prog) if isinstance(prog, list) else str(prog)

    if sd.get("entityRegulationProgramme"):
        return sd.get("entityRegulationProgramme")

    return sd.get("Programs") or entity.get("sourceList", "")



def check_phonetic_match(
    q_words: List[str],
    c_words: List[str],
    is_person: bool = False,
    name_variants: Optional[Dict[str, str]] = None,
) -> Tuple[bool, bool, Dict[str, Any]]:
    """
    Evaluates whether candidate is a phonetic match under T8-6A:
    - every distinctive query token >= 4 chars is paired 1-to-1 with a candidate token
      whose Double Metaphone primary/secondary code matches or matches via curated variants
    - at least one pair is NOT an identical spelling
    - length ratio of each pair is between 0.6 and 1.67
    - for Person search, token counts are equal
    - at least one pair involves a non-weak, non-country word
    Returns (is_strong_phonetic_match, is_weak_phonetic, evidence_dict).
    """
    if name_variants is None:
        name_variants = {**NAME_VARIANTS, **CURATED_NAME_VARIANTS}

    weak_and_country = {w.lower() for w in WEAK_WORDS} | {w.lower() for w in COUNTRY_WORDS}

    q_dist = [w.lower() for w in q_words if len(w) >= 4 and w.lower() not in weak_and_country]
    c_dist = [w.lower() for w in c_words if len(w) >= 4 and w.lower() not in weak_and_country]

    if not q_dist or not c_dist:
        return False, False, {}

    if len(q_dist) != len(c_dist):
        return False, True, {"reason": "person_token_count_mismatch"}

    pairs = []
    used_c = set()
    has_diff_spelling = False
    has_non_weak_pair = False

    for qw in q_dist:
        p_q, s_q = metaphone.doublemetaphone(qw)
        q_codes = {c for c in [p_q, s_q] if c}
        matched = False
        for c_idx, cw in enumerate(c_dist):
            if c_idx in used_c:
                continue
            ratio = len(qw) / len(cw) if len(cw) else 0
            if not (0.6 <= ratio <= 1.67):
                continue

            p_c, s_c = metaphone.doublemetaphone(cw)
            c_codes = {c for c in [p_c, s_c] if c}
            is_variant = (qw in name_variants and cw in name_variants and name_variants[qw] == name_variants[cw])
            code_overlap = bool(q_codes & c_codes)

            if code_overlap or is_variant:
                used_c.add(c_idx)
                matched = True
                if qw != cw:
                    has_diff_spelling = True
                if qw not in weak_and_country and cw not in weak_and_country:
                    has_non_weak_pair = True
                pairs.append({
                    "query_token": qw,
                    "candidate_token": cw,
                    "query_codes": list(q_codes),
                    "cand_codes": list(c_codes),
                    "is_variant": is_variant,
                })
                break
        if not matched:
            return False, True, {"reason": "unmatched_query_token", "token": qw}

    is_strong = (len(pairs) == len(q_dist) and has_diff_spelling and has_non_weak_pair)
    evidence = {
        "pairs": pairs,
        "is_person": is_person,
        "query_distinctive": q_dist,
        "cand_distinctive": c_dist,
    }
    return is_strong, not is_strong, evidence

def tier_single_entity(
    query: str,
    entity: Dict[str, Any],
    query_type: Optional[str] = None,
    dob: Optional[str] = None,
    yob: Optional[str] = None,
    nationality: Optional[str] = None,
    identifiers: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Tier a single candidate entity against the query.
    Returns None if discarded by Rule 6 (< 0.70 without core-name match).
    """
    if not query or not query.strip():
        return None

    score = float(entity.get("match", 0.0))
    primary_name = entity.get("name", "")
    all_aliases = extract_all_aliases(entity)

    if query_type:
        is_person = (query_type.lower() == "person")
    else:
        is_person = (
            entity.get("entityType") == "person"
            or bool(entity.get("person"))
        )

    q_words = normalize_name(query)

    # Evaluate primary name and all aliases
    best_match_type = ""
    best_matched_name = primary_name

    priority_map = {
        "core_name_equal": 5,
        "core_name": 4,
        "core_name_forward": 4,
        "core_name_reverse": 4,
        "partial_name_person": 3,
        "core_name_fuzzy": 2,
        "": 0,
    }

    for candidate_alias in all_aliases:
        c_words = normalize_name(candidate_alias)
        is_m, m_type = check_core_name_match(q_words, c_words, is_person=is_person)
        if is_m:
            if priority_map.get(m_type, 0) > priority_map.get(best_match_type, 0):
                best_match_type = m_type
                best_matched_name = candidate_alias

    core_pass = best_match_type in [
        "core_name_equal",
        "core_name",
        "core_name_forward",
        "core_name_reverse",
    ]

    q_words_norm = q_words
    c_words_matched = normalize_name(best_matched_name)
    q_distinctive = [w for w in q_words_norm if len(w) >= MIN_DISTINCTIVE_WORD_LEN and w not in _EFFECTIVE_WEAK]
    c_distinctive = [w for w in c_words_matched if len(w) >= MIN_DISTINCTIVE_WORD_LEN and w not in _EFFECTIVE_WEAK]

    # B2: A reverse core-name match against a listed name of one word must be 🟠, never 🔴
    # Cap when query has extra distinctive words OR weak/generic words (e.g. "Lotus Logistics Limited" vs "LOTUS"),
    # while preserving country-qualified matches like "Sberbank of Russia" vs "Sberbank".
    is_single_word_reverse_partial = (
        best_match_type == "core_name_reverse"
        and len(c_distinctive) <= 1
        and (
            set(q_distinctive) != set(c_distinctive)
            or bool(set(q_words_norm) & _WEAK_SET)
        )
    )

    # Determine Tier and Reason
    tier = TIER_NO_MATCH
    reason = "none"

    if is_person and score < 0.60:
        # Person searches: candidates below 0.60 are shown as ℹ️ and can never become 🟠 or 🔴
        tier = TIER_BELOW_THRESHOLD
        reason = "below_threshold"
    elif best_match_type == "core_name_fuzzy" and score < POTENTIAL_MATCH_THRESHOLD:
        # A pass that relies on a fuzzy word gives 🟠 with reason core_name_fuzzy, NEVER 🔴
        tier = TIER_POSSIBLE_MATCH
        reason = "core_name_fuzzy_person" if is_person else "core_name_fuzzy"
    elif is_person:
        # Rule 5: Person Rule
        # Person searches: candidates below 0.60 are shown as ℹ️ and can never become 🟠 or 🔴
        if score < 0.60:
            tier = TIER_BELOW_THRESHOLD
            reason = "below_threshold"
        elif best_match_type == "partial_name_person":
            tier = TIER_POSSIBLE_MATCH
            reason = "partial_name_person"
        elif score >= POTENTIAL_MATCH_THRESHOLD:
            tier = TIER_POTENTIAL_MATCH
            reason = (
                "score_and_core_name" if best_match_type == "core_name_equal" else "score"
            )
        elif best_match_type == "core_name_equal":
            tier = TIER_POTENTIAL_MATCH
            reason = "core_name"
        elif score >= POSSIBLE_MATCH_THRESHOLD:
            tier = TIER_POSSIBLE_MATCH
            reason = "score"
        else:
            tier = TIER_BELOW_THRESHOLD
            reason = "below_threshold"

        # Handled uniformly via corroboration assessment below
        pass

    else:
        # Organisation / Entity Rule
        # A reverse core-name match against a listed name of one word must be 🟠, never 🔴
        if best_match_type == "core_name_reverse" and is_single_word_reverse_partial:
            tier = TIER_POSSIBLE_MATCH
            reason = "core_name_reverse"
        elif score >= POTENTIAL_MATCH_THRESHOLD and best_match_type == "core_name_reverse":
            tier = TIER_POTENTIAL_MATCH
            reason = "score_and_core_name_reverse"
        elif best_match_type == "core_name_reverse":
            tier = TIER_POTENTIAL_MATCH
            reason = "core_name_reverse"
        elif score >= POTENTIAL_MATCH_THRESHOLD and core_pass:
            tier = TIER_POTENTIAL_MATCH
            reason = "score_and_core_name"
        elif core_pass:
            tier = TIER_POTENTIAL_MATCH
            reason = "core_name"
        elif score >= POTENTIAL_MATCH_THRESHOLD:
            tier = TIER_POTENTIAL_MATCH
            reason = "score"
        elif score >= POSSIBLE_MATCH_THRESHOLD:
            tier = TIER_POSSIBLE_MATCH
            reason = "score"
        else:
            tier = TIER_BELOW_THRESHOLD
            reason = "below_threshold"

    # For Airline and Organisation searches, a candidate whose entity type is
    # Vessel, Aircraft or Person must be 🟠 at most, with reason type_mismatch.
    is_airline_or_org = (
        query_type is not None
        and query_type.lower() in ["airline", "organisation", "organization"]
    )
    ent_type_raw = str(
        entity.get("entityType")
        or entity.get("type")
        or (entity.get("sourceData") or {}).get("sdnType")
        or ""
    ).lower()

    source_list = entity.get("sourceList", "")
    sd = entity.get("sourceData") or {}
    if not isinstance(sd, dict):
        sd = {}

    # Check raw words in primary name and aliases for corporate keywords before normalization stripped them
    all_raw_text = (primary_name + " " + " ".join(all_aliases)).lower()
    raw_name_tokens = set(re.findall(r"\b[A-Za-z0-9]+\b", all_raw_text))
    company_words_set = {w.lower() for w in COMPANY_TYPE_WORDS} | {w.lower() for w in WEAK_WORDS}
    has_company_words = bool(raw_name_tokens & company_words_set)

    is_truly_vessel = (
        ent_type_raw == "vessel"
        or entity.get("vessel") is not None
        or sd.get("sdnType") == "vessel"
    )
    is_truly_aircraft = (
        ent_type_raw == "aircraft"
        or entity.get("aircraft") is not None
        or sd.get("sdnType") == "aircraft"
    )

    is_truly_person = False
    if not has_company_words:
        if source_list == "us_ofac":
            is_truly_person = (sd.get("sdnType") == "individual" or ent_type_raw in ["person", "individual"])
        elif source_list == "us_csl":
            csl_src = str(sd.get("Source", ""))
            is_truly_person = ("Entity List" not in csl_src and ent_type_raw in ["person", "individual"])
        else:
            is_truly_person = (ent_type_raw in ["person", "individual"])

    is_mismatched_type = is_truly_vessel or is_truly_aircraft or is_truly_person

    is_exact_vessel_match = (
        is_truly_vessel
        and best_match_type == "core_name_equal"
        and len(q_words_norm) >= 2
        and score >= POTENTIAL_MATCH_THRESHOLD
    )
    if is_airline_or_org and is_mismatched_type:
        if is_exact_vessel_match:
            tier = TIER_POTENTIAL_MATCH
            reason = "vessel_type_differs"
        elif tier in [TIER_POTENTIAL_MATCH, TIER_POSSIBLE_MATCH]:
            tier = TIER_POSSIBLE_MATCH
            reason = "type_mismatch"

    # B2 & B3 caps on LIKELY (POTENTIAL_MATCH)
    unicode_q_words = re.findall(r"[^\W_]+", query or "", re.UNICODE)
    if tier == TIER_POTENTIAL_MATCH:
        # B3: Single generic word (e.g. "Bank", "Ltd", "Air", "International", "Airlines") never LIKELY.
        # Count Unicode words so multi-word non-Latin names are never treated as 1 generic word.
        if (len(unicode_q_words) == 0) or (len(unicode_q_words) == 1 and len(q_words_norm) == 1 and q_words_norm[0] in _EFFECTIVE_WEAK_ALL):
            tier = TIER_POSSIBLE_MATCH
            reason = "generic_single_word"
        # B2: Short-name review cap (<= 3 chars single distinctive word after stripping legal suffix, e.g. "ITC Limited" -> "itc";
        # preserves bare 3-char designations like "VTB")
        elif (
            not is_person
            and len(q_words_norm) == 1
            and len(q_words_norm[0]) <= 3
            and len(_WORD_RE.findall(query)) > 1
            and not entity.get("airline_alias_expansion")
            and not entity.get("expanded_from")
            and not identifiers
            and not (is_airline_or_org and get_airline_alias_row(query) is not None)
        ):
            tier = TIER_POSSIBLE_MATCH
            reason = "short_name_review"
        # B2: Score-only org match where only shared word is generic (e.g. "Jio Platforms" vs "T-PLATFORMS")
        elif (
            not is_person
            and not core_pass
            and (entity.get("score_source") == "token_pass" or score < 0.85)
            and not (set(q_distinctive) & set(c_distinctive))
        ):
            tier = TIER_POSSIBLE_MATCH
            reason = "generic_word_overlap_only"
        # B2: Person alias-only match where listed primary name has different word set (Abdul Rahman -> TANTOUSH, Wei Zhang -> WEI, Zhao).
        # Exception (A3): an exact full-name match (case/accent folded or original script) on a strong alias stays LIKELY;
        # keep the cap for weak/low-quality aliases and partial matches.
        elif is_person and best_matched_name != primary_name:
            p_words_set = set(normalize_name(primary_name))
            q_set = set(q_words_norm)
            raw_rf = entity.get("raw_fields") or {}
            alias_qual = f"{raw_rf.get('alt_types', '')} {raw_rf.get('Alias strength', '')}".lower()
            is_weak_alias = ("weak" in alias_qual) or ("low" in alias_qual)
            is_exact_full_alias = (
                len(q_words_norm) >= 3
                and q_words_norm == normalize_name(best_matched_name)
            ) or (
                entity.get("score_source") == "orig_script" and score >= 0.99
            )
            if is_weak_alias or (not is_exact_full_alias and (not (q_set & p_words_set) or (len(p_words_set) == len(q_set) and q_set != p_words_set))):
                tier = TIER_POSSIBLE_MATCH
                reason = "alias_only_match"
        # B2: 1-word org query (>= 4 chars) matching multi-word alias where primary name lacks the query word (Safran -> SAFIRAN AIRPORT SERVICES)
        elif not is_person and len(q_words_norm) == 1 and len(q_words_norm[0]) >= 4 and len(c_words_matched) > 1:
            p_words_set = set(normalize_name(primary_name))
            if q_words_norm[0] not in p_words_set:
                tier = TIER_POSSIBLE_MATCH
                reason = "alias_only_match"

    # A4 / D1: Generic-only overlap on non-person queries is never above INFO (must share at least one rare/distinctive word or near spelling),
    # unless the query matches the full listed name (or all words of a >=3-word listed name, allowing legal-form/typo variants).
    from modules.engine.scoring import _token_similarity_cached
    _all_c_words_covered = (
        bool(q_words_norm) and set(q_words_norm) == set(c_words_matched)
    ) or (
        len(c_words_matched) >= 3
        and all(
            cw in q_words_norm
            or any(
                is_fuzzy_word_pair(qw, cw)
                or (len(qw) >= 5 and len(cw) >= 5 and _token_similarity_cached(qw, cw) >= 0.90)
                for qw in q_words_norm
            )
            for cw in c_words_matched
        )
    )
    if (
        not is_person
        and tier in (TIER_POTENTIAL_MATCH, TIER_POSSIBLE_MATCH)
        and not any(ord(c) > 127 for c in (query or ""))
        and not entity.get("airline_alias_expansion")
        and not entity.get("expanded_from")
        and not entity.get("id_match")
        and entity.get("score_source") != "id_exact"
        and not _all_c_words_covered
    ):
        short_non_weak = (
            [w for w in q_words_norm if w not in _EFFECTIVE_WEAK_ALL and 3 <= len(w) < MIN_DISTINCTIVE_WORD_LEN]
            if len(q_words_norm) <= 2
            else []
        )
        q_dist_check = list(dict.fromkeys(q_distinctive + short_non_weak))
        c_dist_check = (
            [w for w in c_words_matched if w not in _EFFECTIVE_WEAK_ALL and (len(w) >= MIN_DISTINCTIVE_WORD_LEN or bool(short_non_weak))]
            if (not q_distinctive or short_non_weak)
            else c_distinctive
        )
        has_non_weak_overlap = bool(set(q_dist_check) & set(c_dist_check)) if q_dist_check else False
        if not has_non_weak_overlap and q_dist_check and entity.get("altNames"):
            alt_tokens_all = {
                w
                for an in (entity.get("altNames") or [])
                for w in normalize_name(str(an))
                if (len(w) >= MIN_DISTINCTIVE_WORD_LEN or short_non_weak) and w not in _EFFECTIVE_WEAK_ALL
            }
            has_non_weak_overlap = bool(set(q_dist_check) & alt_tokens_all)
        if not has_non_weak_overlap and q_dist_check:
            c_fuzzy_pool = c_dist_check if c_dist_check else [w for w in c_words_matched if len(w) >= 5]
            has_non_weak_overlap = any(
                is_fuzzy_word_pair(qw, cw)
                or (len(qw) >= 5 and len(cw) >= 5 and _token_similarity_cached(qw, cw) >= 0.85)
                or (
                    min(len(qw), len(cw)) == 4
                    and max(len(qw), len(cw)) == 5
                    and _token_similarity_cached(qw, cw) >= 0.85
                    and (qw in cw or cw in qw or sum(1 for a, b in zip(qw, cw) if a != b) <= 1 or difflib.SequenceMatcher(None, qw, cw).ratio() >= 0.88)
                )
                for qw in q_dist_check
                for cw in c_fuzzy_pool
            )
        if not has_non_weak_overlap:
            tier = TIER_BELOW_THRESHOLD
            reason = "generic_word_overlap_only"

    # Single-surname transliteration/phonetic support for Person searches (score >= 0.60)
    # e.g. Deripasca vs DERIPASKA Oleg Vladimirovich when full name has multiple tokens.
    if (
        PHONETIC_ENABLED
        and is_person
        and tier in [TIER_BELOW_THRESHOLD, TIER_NO_MATCH]
        and score >= 0.60
        and len(q_words_norm) == 1
        and len(q_words_norm[0]) >= 8
        and q_words_norm[0] not in _EFFECTIVE_WEAK_ALL
    ):
        qw_s = q_words_norm[0]
        pq_s, sq_s = metaphone.doublemetaphone(qw_s)
        q_codes_s = {c for c in (pq_s, sq_s) if c}
        if q_codes_s:
            for cand_name in [best_matched_name] + all_aliases:
                for cw_s in normalize_name(cand_name):
                    if len(cw_s) < 6 or cw_s in _EFFECTIVE_WEAK_ALL or qw_s == cw_s:
                        continue
                    pc_s, sc_s = metaphone.doublemetaphone(cw_s)
                    c_codes_s = {c for c in (pc_s, sc_s) if c}
                    if (q_codes_s & c_codes_s) and _token_similarity_cached(qw_s, cw_s) >= 0.87:
                        sec_conflict = check_secondary_identifier_conflict(entity, dob=dob, yob=yob, nationality=nationality)
                        if sec_conflict:
                            tier = TIER_BELOW_THRESHOLD
                            reason = "secondary_identifier_conflict"
                        else:
                            tier = TIER_POSSIBLE_MATCH
                            reason = "phonetic_name_person"
                            best_matched_name = cand_name
                            entity["phonetic_matched"] = True
                        break
                if tier == TIER_POSSIBLE_MATCH:
                    break

    # Phonetic matching layer (capped at 🟠 with reason phonetic_match / phonetic_name_person)
    if PHONETIC_ENABLED and tier in [TIER_BELOW_THRESHOLD, TIER_NO_MATCH] and not (is_airline_or_org and (is_truly_person or is_truly_vessel or is_truly_aircraft)):
        ph_strong = False
        ph_evidence = {}
        for cand_name in [best_matched_name] + all_aliases:
            c_cand_words = normalize_name(cand_name)
            is_s, is_w, ev = check_phonetic_match(
                q_words=q_words,
                c_words=c_cand_words,
                is_person=is_person,
                name_variants={**NAME_VARIANTS, **CURATED_NAME_VARIANTS},
            )
            if is_s:
                ph_strong = True
                ph_evidence = ev
                best_matched_name = cand_name
                break
            elif is_w and not ph_evidence:
                ph_evidence = ev

        if ph_strong:
            sec_conflict = is_person and check_secondary_identifier_conflict(entity, dob=dob, yob=yob, nationality=nationality)
            if sec_conflict:
                tier = TIER_BELOW_THRESHOLD
                reason = "secondary_identifier_conflict"
            elif score >= 0.60:
                tier = TIER_POSSIBLE_MATCH
                reason = "phonetic_name_person" if is_person else "phonetic_match"
            else:
                tier = TIER_BELOW_THRESHOLD
                reason = "phonetic_match"
            entity["phonetic_evidence"] = ph_evidence
            entity["phonetic_matched"] = True
        elif ph_evidence:
            if tier == TIER_BELOW_THRESHOLD:
                reason = "phonetic_weak"
            entity["phonetic_evidence"] = ph_evidence


    from modules.screening.identifiers import assess_corroboration, apply_identifier_and_conflict_rules
    corrob = assess_corroboration(
        entity,
        dob=dob,
        yob=yob,
        nationality=nationality,
        identifiers=identifiers,
    )
    tier, reason = apply_identifier_and_conflict_rules(tier, reason, corrob)

    # Discard raw name-score candidates below DISPLAY_MIN_MATCH (0.50)
    # Candidates below 0.50 survive ONLY via explicit bypass paths:
    # 1. exact identifier (id_match / exact_id)
    # 2. airline alias expansion (airline_alias_expansion)
    # 3. phonetic layer (phonetic_* or phonetic_evidence)
    # 4. transliteration
    # 5. token pass (distinctive word match)
    is_bypass = (
        entity.get("score_source") in ["token_pass", "airline_alias_expansion", "transliteration", "exact_id", "id_match"]
        or entity.get("id_match") is True
        or entity.get("airline_alias_expansion") is True
        or entity.get("expanded_from") is not None
        or entity.get("is_transliteration") is True
        or reason in ["phonetic_match", "phonetic_name_person"]
        or entity.get("phonetic_matched") is True
        or bool(corrob and corrob.get("exact_id_match"))
    )

    if score < DISPLAY_MIN_MATCH and not is_bypass:
        return None

    tier_icon = (
        "🔴" if tier == TIER_POTENTIAL_MATCH
        else ("🟠" if tier == TIER_POSSIBLE_MATCH
        else ("ℹ️" if tier == TIER_BELOW_THRESHOLD
        else ("✅" if tier == TIER_NO_MATCH else "⚪")))
    )

    label = None
    if tier == TIER_BELOW_THRESHOLD:
        label = "Shown for information — below match threshold"

    score_source = "token_pass" if score < 0.60 else entity.get("score_source", "query")
    common_name_prompt = None
    if is_person and tier == TIER_POTENTIAL_MATCH and not dob and not yob and not nationality and len(q_words_norm) <= 2:
        common_name_prompt = "Common name: add date of birth or nationality"

    return {
        "tier": tier,
        "tier_icon": tier_icon,
        "label": label,
        "reason": reason,
        "score": score,
        "raw_score": score,
        "tier_reason": reason,
        "score_source": score_source,
        "common_name_prompt": common_name_prompt,
        "primary_name": primary_name,
        "matched_name": best_matched_name,
        "entity_type": "person" if is_person else (entity.get("entityType") or "organisation"),
        "program": extract_program_info(entity),
        "source_list": entity.get("sourceList", ""),
        "source_id": entity.get("sourceID", ""),
        "core_pass": core_pass or (best_match_type == "partial_name_person"),
        "corroboration": corrob,
        "entity": entity,
    }


AIRLINE_ALIASES_CSV = Path(__file__).resolve().parent.parent.parent / "data" / "aviation" / "airline_aliases.csv"
_AIRLINE_ALIASES_CACHE: Optional[List[Tuple[set[str], set[str], Dict[str, Any]]]] = None


def _load_airline_aliases_cache() -> List[Tuple[set[str], set[str], Dict[str, Any]]]:
    global _AIRLINE_ALIASES_CACHE
    if _AIRLINE_ALIASES_CACHE is not None:
        return _AIRLINE_ALIASES_CACHE
    entries: List[Tuple[set[str], set[str], Dict[str, Any]]] = []
    if not AIRLINE_ALIASES_CSV.is_file():
        _AIRLINE_ALIASES_CACHE = entries
        return entries
    try:
        with open(AIRLINE_ALIASES_CSV, mode="r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                canonical = row.get("canonical airline", "").strip()
                aliases = [a.strip() for a in row.get("aliases", "").split(";") if a.strip()]
                icao = row.get("ICAO", "").strip().upper()
                iata = row.get("IATA", "").strip().upper()
                all_aliases: List[str] = []
                for name in [canonical] + aliases:
                    if name and name not in all_aliases:
                        all_aliases.append(name)
                amb_raw = row.get("ambiguous", "")
                amb_list = [a.strip() for a in amb_raw.split(";") if a.strip()]
                norm_names = {" ".join(normalize_name(n)) for n in all_aliases if n}
                norm_names.discard("")
                codes = {c for c in (icao, iata) if c}
                payload = {
                    "canonical": canonical,
                    "aliases": all_aliases,
                    "icao": icao,
                    "iata": iata,
                    "ambiguous_aliases": set(amb_list) | {a for a in all_aliases if len(a.strip()) <= 4},
                }
                entries.append((codes, norm_names, payload))
    except (OSError, csv.Error) as e:
        logger.warning(f"Error reading airline aliases file: {e}")
    _AIRLINE_ALIASES_CACHE = entries
    return entries


def get_airline_alias_row(query: str) -> Optional[Dict[str, Any]]:
    """Check if query matches any row in airline_aliases.csv by alias, canonical name, ICAO, or IATA."""
    entries = _load_airline_aliases_cache()
    if not entries:
        return None
    q_norm = " ".join(normalize_name(query))
    q_upper = query.strip().upper()
    for codes, norm_names, payload in entries:
        if (q_upper and q_upper in codes) or (q_norm and q_norm in norm_names):
            return payload
    return None



def _screen_direct_all_lists(
    query: str,
    client: ScreeningClient,
    query_type: Optional[str] = None,
    dob: Optional[str] = None,
    yob: Optional[str] = None,
    nationality: Optional[str] = None,
    identifiers: Optional[List[str]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Screen a query directly against all 5 lists."""
    results_by_source: Dict[str, Dict[str, Any]] = {}

    tier_order = {
        TIER_POTENTIAL_MATCH: 3,
        TIER_POSSIBLE_MATCH: 2,
        TIER_NO_MATCH: 1,
        TIER_NOT_CHECKED: 0,
    }

    is_person_search = (query_type and query_type.lower() == "person")

    for src in SOURCE_LISTS:
        # Candidate retrieval: DISPLAY_MIN_MATCH (0.50)
        retrieval_min_match = DISPLAY_MIN_MATCH
        retrieval_limit = 50
        resp = client.search(
            name=query, min_match=retrieval_min_match, source=src, limit=retrieval_limit
        )

        raw_entities = resp.get("results", {}).get("entities") or []
        entity_map = {e.get("sourceID"): e for e in raw_entities if e.get("sourceID")}

        # Identifier retrieval pass: ensure exact identifier matches are retrieved even if name differs
        if identifiers:
            for ident in identifiers:
                ident_str = str(ident or "").strip()
                if not ident_str:
                    continue
                id_resp = client.search(name=ident_str, min_match=0.0, source=src, limit=25)
                for ie in id_resp.get("results", {}).get("entities") or []:
                    sid = ie.get("sourceID")
                    if sid and sid not in entity_map:
                        ie_copy = dict(ie)
                        ie_copy.setdefault("score_source", "id_exact")
                        entity_map[sid] = ie_copy

        # Extra retrieval pass: Query distinctive words (>= 4 chars, non-weak)
        # Run token pass ONLY for Organisation and Airline searches, NEVER for Person searches
        if not is_person_search and query_type and query_type.lower() in ["organisation", "organization", "airline"]:
            q_tokens = normalize_name(query)
            weak_set = {w.lower() for w in WEAK_WORDS}
            country_set = {w.lower() for w in COUNTRY_WORDS}
            company_words = {w.lower() for phrase in COMPANY_TYPE_WORDS for w in re.findall(r"\w+", phrase)}
            company_words.update({"joint", "stock", "commercial", "enterprise", "industrial"})
            effective_weak = weak_set | country_set | company_words | _SECTOR_SET
            distinctive_tokens = [w for w in q_tokens if w not in effective_weak and len(w) >= 4]

            for token in distinctive_tokens:
                extra_resp = client.search(
                    name=token, min_match=DISPLAY_MIN_MATCH, source=src, limit=100
                )
                extra_entities = extra_resp.get("results", {}).get("entities") or []
                for ee in extra_entities:
                    sid = ee.get("sourceID")
                    if sid and (sid not in entity_map or float(ee.get("match", 0)) > float(entity_map[sid].get("match", 0))):
                        ee_copy = dict(ee)
                        ee_copy["score_source"] = "token_pass"
                        entity_map[sid] = ee_copy

        merged_raw_entities = list(entity_map.values())

        if resp.get("status") == "unavailable" and not merged_raw_entities:
            unavail_hit = {
                "tier": TIER_NOT_CHECKED,
                "tier_icon": "⚪",
                "reason": "engine_unavailable",
                "score": 0.0,
                "score_source": "query",
                "primary_name": "—",
                "matched_name": "—",
                "entity_type": query_type or "organisation",
                "program": "—",
                "source_list": src,
                "source_id": "—",
                "expanded_from": None,
                "error": resp.get("error"),
                "below_threshold_count": 0,
                "red_count": 0,
                "orange_count": 0,
                "limit_reached": False,
            }
            results_by_source[src] = {
                "best_hit": unavail_hit,
                "red_hits": [],
                "orange_hits": [],
                "info_hits": [],
                "all_candidates": [],
                "limit_reached": False,
            }
            continue

        red_hits: List[Dict[str, Any]] = []
        orange_hits: List[Dict[str, Any]] = []
        info_hits: List[Dict[str, Any]] = []

        for ent in merged_raw_entities:
            tiered = tier_single_entity(
                query=query,
                entity=ent,
                query_type=query_type,
                dob=dob,
                yob=yob,
                nationality=nationality,
                identifiers=identifiers,
            )
            if tiered is not None:
                tiered["score_source"] = ent.get("score_source") or tiered.get("score_source") or "query"
                tiered["expanded_from"] = None

                if tiered["tier"] == TIER_POTENTIAL_MATCH:
                    red_hits.append(tiered)
                elif tiered["tier"] == TIER_POSSIBLE_MATCH:
                    orange_hits.append(tiered)
                else:
                    info_hits.append(tiered)

        red_hits.sort(key=lambda x: (-x["score"], str(x.get("source_list", "") or src), str(x.get("source_id", "") or "")))
        orange_hits.sort(key=lambda x: (-x["score"], str(x.get("source_list", "") or src), str(x.get("source_id", "") or "")))
        info_hits.sort(key=lambda x: (-x["score"], str(x.get("source_list", "") or src), str(x.get("source_id", "") or "")))

        all_candidates = red_hits + orange_hits + info_hits
        limit_reached = len(all_candidates) >= DISPLAY_LIMIT
        display_candidates = all_candidates[:DISPLAY_LIMIT]
        display_info = [c for c in display_candidates if c["tier"] == TIER_BELOW_THRESHOLD]
        display_red = [c for c in display_candidates if c["tier"] == TIER_POTENTIAL_MATCH]
        display_orange = [c for c in display_candidates if c["tier"] == TIER_POSSIBLE_MATCH]

        if display_red:
            best_hit = dict(display_red[0])
        elif display_orange:
            best_hit = dict(display_orange[0])
        else:
            best_hit = {
                "tier": TIER_NO_MATCH,
                "tier_icon": "✅",
                "reason": "none",
                "score": 0.0,
                "raw_score": 0.0,
                "tier_reason": "none",
                "score_source": "query",
                "primary_name": "—",
                "matched_name": "—",
                "entity_type": query_type or "organisation",
                "program": "—",
                "source_list": src,
                "source_id": "—",
                "expanded_from": None,
            }

        best_hit["below_threshold_count"] = len(display_info)
        best_hit["red_count"] = len(display_red)
        best_hit["orange_count"] = len(display_orange)
        best_hit["limit_reached"] = limit_reached
        if best_hit["tier"] == TIER_NO_MATCH and len(display_info) > 0:
            best_hit["note"] = f"({len(display_info)} candidates below threshold — see list)"

        results_by_source[src] = {
            "best_hit": best_hit,
            "red_hits": display_red,
            "orange_hits": display_orange,
            "info_hits": display_info,
            "all_candidates": display_candidates,
            "limit_reached": limit_reached,
        }

    return results_by_source


def screen_query_all_lists(
    query: str,
    client: Optional[ScreeningClient] = None,
    query_type: Optional[str] = None,
    dob: Optional[str] = None,
    yob: Optional[str] = None,
    nationality: Optional[str] = None,
    enable_transliteration: bool = False,
    identifiers: Optional[List[str]] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    Screen a query across all 5 lists, applying all rules.
    If query matches airline_aliases.csv, expands across canonical name and all aliases.
    Returns for each list:
      - 'best_hit': Dict with top hit metadata (including 'expanded_from')
      - 'red_hits': All POTENTIAL_MATCH (🔴) hits
      - 'orange_hits': Top 3 POSSIBLE_MATCH_REVIEW (🟠) hits
      - 'info_hits': All BELOW_THRESHOLD (ℹ️) hits
      - 'all_candidates': All candidates sorted by tier then score
      - 'limit_reached': bool indicating if DISPLAY_LIMIT was reached
    """
    if client is None:
        client = ScreeningClient()

    if not query or not query.strip():
        results_by_source: Dict[str, Dict[str, Any]] = {}
        for src in SOURCE_LISTS:
            empty_hit = {
                "tier": TIER_NO_MATCH,
                "tier_icon": "✅",
                "reason": "none",
                "score": 0.0,
                "score_source": "query",
                "primary_name": "—",
                "matched_name": "—",
                "entity_type": query_type or "organisation",
                "program": "—",
                "source_list": src,
                "source_id": "—",
                "expanded_from": None,
                "below_threshold_count": 0,
                "red_count": 0,
                "orange_count": 0,
                "limit_reached": False,
            }
            results_by_source[src] = {
                "best_hit": empty_hit,
                "red_hits": [],
                "orange_hits": [],
                "info_hits": [],
                "all_candidates": [],
                "limit_reached": False,
            }
        return results_by_source

    # Query length cap: no real entity name exceeds ~200 chars.
    # Truncate to avoid O(N) scans on adversarial/garbage input.
    MAX_QUERY_LEN = 200
    if len(query) > MAX_QUERY_LEN:
        logger.debug("Query truncated from %d to %d chars", len(query), MAX_QUERY_LEN)
        query = query[:MAX_QUERY_LEN]

    q_stripped = query.strip()
    is_airline_or_org = (
        query_type is None
        or query_type.lower() in ["airline", "organisation", "organization"]
    )
    expansion_row = get_airline_alias_row(q_stripped) if is_airline_or_org else None

    # B3: Reject input with no letters ("*", "%", "..") and 1-2 char queries unless identifier/alias route
    has_letters = any(ch.isalpha() for ch in q_stripped)
    reject_reason: Optional[str] = None
    if not has_letters and not identifiers:
        reject_reason = "no_letters"
    elif len(q_stripped) <= 2 and not identifiers and expansion_row is None:
        reject_reason = "query_too_short"

    if reject_reason is not None:
        results_by_source = {}
        for src in SOURCE_LISTS:
            rej_hit = {
                "tier": TIER_NO_MATCH,
                "tier_icon": "✅",
                "reason": reject_reason,
                "rejected": True,
                "score": 0.0,
                "score_source": "query",
                "primary_name": "—",
                "matched_name": "—",
                "entity_type": query_type or "organisation",
                "program": "—",
                "source_list": src,
                "source_id": "—",
                "expanded_from": None,
                "below_threshold_count": 0,
                "red_count": 0,
                "orange_count": 0,
                "limit_reached": False,
            }
            results_by_source[src] = {
                "best_hit": rej_hit,
                "red_hits": [],
                "orange_hits": [],
                "info_hits": [],
                "all_candidates": [],
                "limit_reached": False,
                "rejected": True,
                "reject_reason": reject_reason,
            }
        return results_by_source

    direct_results = _screen_direct_all_lists(
        query=query,
        client=client,
        query_type=query_type,
        dob=dob,
        yob=yob,
        nationality=nationality,
        identifiers=identifiers,
    )

    # Query expansion through the airline alias table

    if expansion_row:
        all_expanded_aliases = expansion_row.get("aliases", [])
        # De-duplicate alias queries after normalisation
        query_norm_tuple = tuple(normalize_name(query))
        seen_norm_aliases = {query_norm_tuple}
        filtered_aliases = []
        for exp_alias in all_expanded_aliases:
            if exp_alias.strip().lower() == query.strip().lower():
                continue
            norm_a = tuple(normalize_name(exp_alias))
            if not norm_a or norm_a in seen_norm_aliases:
                continue
            seen_norm_aliases.add(norm_a)
            filtered_aliases.append(exp_alias)

        ambiguous_set = expansion_row.get("ambiguous_aliases", set())
        for exp_alias in filtered_aliases:
            is_ambiguous = (exp_alias in ambiguous_set or len(exp_alias.strip()) <= 4)
            exp_res = _screen_direct_all_lists(
                query=exp_alias,
                client=client,
                query_type="airline",
                dob=dob,
                yob=yob,
                nationality=nationality,
                identifiers=identifiers,
            )
            for src in SOURCE_LISTS:
                cur_best = direct_results[src]["best_hit"]
                exp_best = exp_res[src]["best_hit"]

                if exp_best["tier"] == TIER_POTENTIAL_MATCH:
                    if is_ambiguous:
                        # A hit that matched ONLY through an ambiguous alias is capped at 🟠 with reason alias_ambiguous
                        if cur_best["tier"] != TIER_POTENTIAL_MATCH:
                            exp_best_copy = dict(exp_best)
                            exp_best_copy["tier"] = TIER_POSSIBLE_MATCH
                            exp_best_copy["tier_icon"] = "🟠"
                            exp_best_copy["reason"] = "alias_ambiguous"
                            exp_best_copy["tier_reason"] = "alias_ambiguous"
                            exp_best_copy["expanded_from"] = exp_alias
                            if cur_best["tier"] == TIER_NO_MATCH or (cur_best.get("expanded_from") and exp_best["score"] > cur_best["score"]):
                                direct_results[src]["best_hit"] = exp_best_copy
                            if exp_best_copy not in direct_results[src]["orange_hits"]:
                                direct_results[src]["orange_hits"].append(exp_best_copy)
                    else:
                        if cur_best["tier"] != TIER_POTENTIAL_MATCH or (cur_best.get("expanded_from") and exp_best["score"] > cur_best["score"]):
                            exp_best_copy = dict(exp_best)
                            exp_best_copy["expanded_from"] = exp_alias
                            direct_results[src]["best_hit"] = exp_best_copy
                            if exp_best_copy not in direct_results[src]["red_hits"]:
                                direct_results[src]["red_hits"].insert(0, exp_best_copy)
                elif exp_best["tier"] == TIER_POSSIBLE_MATCH and cur_best["tier"] == TIER_NO_MATCH:
                    exp_best_copy = dict(exp_best)
                    exp_best_copy["expanded_from"] = exp_alias
                    if is_ambiguous:
                        exp_best_copy["reason"] = "alias_ambiguous"
                        exp_best_copy["tier_reason"] = "alias_ambiguous"
                    direct_results[src]["best_hit"] = exp_best_copy
                    direct_results[src]["orange_hits"].append(exp_best_copy)

                # Merge expanded candidates into all_candidates and info_hits if not present
                existing_cands = {c.get("source_id"): c for c in direct_results[src]["all_candidates"] if c.get("source_id")}
                for cand in exp_res[src].get("all_candidates", []):
                    sid = cand.get("source_id")
                    if not sid:
                        continue
                    if sid not in existing_cands:
                        cand_copy = dict(cand)
                        cand_copy["expanded_from"] = exp_alias
                        if is_ambiguous and cand_copy.get("tier") == TIER_POTENTIAL_MATCH:
                            cand_copy["tier"] = TIER_POSSIBLE_MATCH
                            cand_copy["tier_icon"] = "🟠"
                            cand_copy["reason"] = "alias_ambiguous"
                            cand_copy["tier_reason"] = "alias_ambiguous"

                        direct_results[src]["all_candidates"].append(cand_copy)
                        existing_cands[sid] = cand_copy
                        if cand_copy.get("tier") == TIER_BELOW_THRESHOLD:
                            direct_results[src]["info_hits"].append(cand_copy)
                        elif cand_copy.get("tier") == TIER_POSSIBLE_MATCH and cand_copy not in direct_results[src]["orange_hits"]:
                            direct_results[src]["orange_hits"].append(cand_copy)
                        elif cand_copy.get("tier") == TIER_POTENTIAL_MATCH and cand_copy not in direct_results[src]["red_hits"]:
                            direct_results[src]["red_hits"].append(cand_copy)
                    else:
                        existing = existing_cands[sid]
                        if cand.get("score", 0.0) > existing.get("score", 0.0):
                            existing["score"] = cand.get("score")
                            existing["raw_score"] = cand.get("raw_score", cand.get("score"))
                            existing["tier"] = cand.get("tier")
                            existing["tier_icon"] = cand.get("tier_icon")
                            existing["matched_name"] = cand.get("matched_name")
                            existing["expanded_from"] = exp_alias

                # Refresh counts on best_hit
                direct_results[src]["best_hit"]["below_threshold_count"] = len(direct_results[src]["info_hits"])
                direct_results[src]["best_hit"]["red_count"] = len(direct_results[src]["red_hits"])
                direct_results[src]["best_hit"]["orange_count"] = len(direct_results[src]["orange_hits"])
                if direct_results[src]["best_hit"]["tier"] == TIER_NO_MATCH and len(direct_results[src]["info_hits"]) > 0:
                    direct_results[src]["best_hit"]["note"] = f"({len(direct_results[src]['info_hits'])} candidates below threshold — see list)"

    # Non-Latin input detection and metadata
    is_nl, nl_warning, transliterated = get_transliteration(query)
    for src in SOURCE_LISTS:
        direct_results[src]["is_non_latin"] = is_nl
        direct_results[src]["non_latin_warning"] = nl_warning
        direct_results[src]["transliterated"] = transliterated
        direct_results[src]["searched_as"] = f"searched as: {transliterated}" if transliterated else None
        if is_nl:
            direct_results[src]["warning"] = nl_warning
            direct_results[src]["best_hit"]["warning"] = nl_warning

    if enable_transliteration and is_nl and transliterated:
        tl_res = _screen_direct_all_lists(
            query=transliterated,
            client=client,
            query_type=query_type,
            dob=dob,
            yob=yob,
            nationality=nationality,
        )
        for src in SOURCE_LISTS:
            cur_best = direct_results[src]["best_hit"]
            tl_best = tl_res[src]["best_hit"]
            # B2: Transliteration-only matches are capped at POSSIBLE (🟠), never LIKELY (🔴)
            if tl_best["tier"] in (TIER_POTENTIAL_MATCH, TIER_POSSIBLE_MATCH):
                tl_copy = dict(tl_best)
                tl_copy["transliterated_from"] = query
                if tl_copy["tier"] == TIER_POTENTIAL_MATCH:
                    tl_copy["tier"] = TIER_POSSIBLE_MATCH
                    tl_copy["tier_icon"] = "🟠"
                    tl_copy["reason"] = "transliteration_match"
                    tl_copy["tier_reason"] = "transliteration_match"
                if cur_best["tier"] == TIER_NO_MATCH or cur_best["tier"] == TIER_BELOW_THRESHOLD:
                    direct_results[src]["best_hit"] = tl_copy
                if tl_copy not in direct_results[src]["orange_hits"]:
                    direct_results[src]["orange_hits"].append(tl_copy)
                direct_results[src]["best_hit"]["orange_count"] = len(direct_results[src]["orange_hits"])

    # Targeted Person transliteration / concatenated-word fallback (strictly capped at POSSIBLE)
    if (
        not is_nl
        and (query_type or "").lower() == "person"
        and not any(direct_results[s]["best_hit"]["tier"] in (TIER_POTENTIAL_MATCH, TIER_POSSIBLE_MATCH) for s in SOURCE_LISTS)
    ):
        q_stripped = (query or "").strip()
        p_norm = normalize_name(q_stripped)
        alt_query: Optional[str] = None
        if len(p_norm) == 1:
            camel_split = re.sub(r"([a-z])([A-Z])", r"\1 \2", q_stripped)
            if camel_split != q_stripped and len(normalize_name(camel_split)) >= 2:
                alt_query = camel_split
            else:
                tok = p_norm[0]
                t_alt = tok
                if len(t_alt) >= 6 and t_alt.endswith("off"):
                    t_alt = t_alt[:-3] + "ov"
                elif len(t_alt) >= 6 and t_alt.endswith("eff"):
                    t_alt = t_alt[:-3] + "ev"
                if "tch" in t_alt:
                    t_alt = t_alt.replace("tch", "ch")
                if t_alt != tok:
                    alt_query = t_alt
        if alt_query:
            tl_res = _screen_direct_all_lists(
                query=alt_query,
                client=client,
                query_type=query_type,
                dob=dob,
                yob=yob,
                nationality=nationality,
                identifiers=identifiers,
            )
            for src in SOURCE_LISTS:
                cur_best = direct_results[src]["best_hit"]
                tl_best = tl_res[src]["best_hit"]
                if tl_best["tier"] in (TIER_POTENTIAL_MATCH, TIER_POSSIBLE_MATCH):
                    tl_copy = dict(tl_best)
                    tl_copy["transliterated_from"] = query
                    if tl_copy["tier"] == TIER_POTENTIAL_MATCH:
                        tl_copy["tier"] = TIER_POSSIBLE_MATCH
                        tl_copy["tier_icon"] = "🟠"
                        tl_copy["reason"] = "transliteration_match"
                        tl_copy["tier_reason"] = "transliteration_match"
                    if cur_best["tier"] in (TIER_NO_MATCH, TIER_BELOW_THRESHOLD):
                        direct_results[src]["best_hit"] = tl_copy
                    if tl_copy not in direct_results[src]["orange_hits"]:
                        direct_results[src]["orange_hits"].append(tl_copy)
                    direct_results[src]["best_hit"]["orange_count"] = len(direct_results[src]["orange_hits"])

    return direct_results



# Backward-compatible wrapper for previous smoke runner
def screen_query_per_list(
    query: str,
    client: Optional[ScreeningClient] = None,
    query_type: Optional[str] = None,
    dob: Optional[str] = None,
    yob: Optional[str] = None,
    nationality: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """Backward compatible wrapper returning best_hit per source."""
    full_results = screen_query_all_lists(
        query=query,
        client=client,
        query_type=query_type,
        dob=dob,
        yob=yob,
        nationality=nationality,
    )
    return {src: data["best_hit"] for src, data in full_results.items()}


def mha_source_name(match_rec: Dict[str, Any]) -> str:
    """Map an IndiaClient match record to its canonical MHA source_list ID."""
    rec_id = str(match_rec.get("id") or "")
    sched = str(match_rec.get("schedule") or "").lower()
    if rec_id.startswith("IN-UAPA-IND") or "fourth schedule" in sched:
        return "in_mha_fourth_schedule"
    if rec_id.startswith("IN-UAPA-ASSOC") or "unlawful" in sched:
        return "in_mha_unlawful_assoc"
    return "in_mha_first_schedule"


def tier_india_results(
    query: str,
    india_res: Dict[str, Any],
    query_type: Optional[str] = None,
    dob: Optional[str] = None,
    yob: Optional[str] = None,
    nationality: Optional[str] = None,
    identifiers: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Route IndiaClient matches through tier_single_entity so all tiering rules and caps apply."""
    in_tier = str(india_res.get("tier") or TIER_NO_MATCH)
    if in_tier == TIER_NOT_CHECKED or india_res.get("finding") == "SOURCE_UNAVAILABLE":
        return {
            "tier": TIER_NOT_CHECKED,
            "tier_icon": "⚪",
            "hits": [],
            "red_hits": [],
            "orange_hits": [],
            "info_hits": [],
        }

    # Respect B3 input rejection rules
    q_stripped = (query or "").strip()
    is_airline_or_org = (
        query_type is None
        or query_type.lower() in ["airline", "organisation", "organization"]
    )
    expansion_row = get_airline_alias_row(q_stripped) if is_airline_or_org else None
    if not any(ch.isalpha() for ch in q_stripped) and not identifiers:
        return {"tier": TIER_NO_MATCH, "tier_icon": "✅", "hits": [], "red_hits": [], "orange_hits": [], "info_hits": []}
    if len(q_stripped) <= 2 and not identifiers and expansion_row is None:
        return {"tier": TIER_NO_MATCH, "tier_icon": "✅", "hits": [], "red_hits": [], "orange_hits": [], "info_hits": []}

    tiered_hits: List[Dict[str, Any]] = []
    red_hits: List[Dict[str, Any]] = []
    orange_hits: List[Dict[str, Any]] = []
    info_hits: List[Dict[str, Any]] = []

    matches = list(india_res.get("matches") or [])[:50]
    for m in matches:
        src = mha_source_name(m)
        is_ind = str(m.get("schema") or "").lower() == "person" or src == "in_mha_fourth_schedule"
        ent_type = "person" if is_ind else "organization"
        listed_name = str(m.get("listed_name") or "")
        matched_name = str(m.get("matched_name") or listed_name)
        alt_names = list(m.get("aliases") or [])
        if matched_name and matched_name != listed_name and matched_name not in alt_names:
            alt_names.append(matched_name)
        entity = {
            "name": listed_name,
            "match": float(m.get("score") or 0.0),
            "entityType": ent_type,
            "sourceList": src,
            "sourceID": str(m.get("id") or ""),
            "score_source": "mha_register",
            "person": {"name": listed_name, "altNames": alt_names} if is_ind else None,
            "business": {"name": listed_name, "altNames": alt_names} if not is_ind else None,
            "sourceData": {
                "Programs": m.get("schedule") or "",
                "authority_id": m.get("authority_id"),
                "schedule": m.get("schedule"),
                "parent_organization": m.get("parent_organization"),
                "source_url": m.get("source_url"),
                "publication_date": m.get("publication_date"),
                "notification_no": m.get("notification_no"),
                "notification_date": m.get("notification_date"),
                "declaration_date": m.get("declaration_date"),
                "extension_date": m.get("extension_date"),
                "father_name": m.get("father_name"),
                "address": m.get("address"),
                "nationality": m.get("nationality"),
                "dob": m.get("dob"),
            },
        }
        tiered = tier_single_entity(
            query=query[:200],
            entity=entity,
            query_type=query_type,
            dob=dob,
            yob=yob,
            nationality=nationality,
            identifiers=identifiers,
        )
        if tiered is None:
            continue
        tiered["record_id"] = tiered.get("source_id") or str(m.get("id") or "")
        tiered["aliases"] = alt_names
        tiered["authority_id"] = m.get("authority_id")
        tiered["parent_organization"] = m.get("parent_organization")
        tiered["schedule"] = m.get("schedule")
        tiered["source_url"] = m.get("source_url")
        tiered["publication_date"] = m.get("publication_date")
        tiered_hits.append(tiered)
        if tiered["tier"] == TIER_POTENTIAL_MATCH:
            red_hits.append(tiered)
        elif tiered["tier"] == TIER_POSSIBLE_MATCH:
            orange_hits.append(tiered)
        elif tiered["tier"] == TIER_BELOW_THRESHOLD:
            info_hits.append(tiered)

    if red_hits:
        overall = TIER_POTENTIAL_MATCH
        icon = "🔴"
    elif orange_hits:
        overall = TIER_POSSIBLE_MATCH
        icon = "🟠"
    elif info_hits:
        overall = TIER_BELOW_THRESHOLD
        icon = "ℹ️"
    else:
        overall = TIER_NO_MATCH
        icon = "✅"

    return {
        "tier": overall,
        "tier_icon": icon,
        "hits": tiered_hits,
        "red_hits": red_hits,
        "orange_hits": orange_hits,
        "info_hits": info_hits,
    }
