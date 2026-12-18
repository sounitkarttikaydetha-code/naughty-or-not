"""Part D: Independent profile-quality check (does NOT import merge code).

Evaluates consolidated profile quality against an independent answer key built
from official cross-references (UN ref numbers, CSL-from-OFAC, shared passport,
IMO, registration, and tail numbers), plus same-name/different-DOB tests,
200 merged + 100 near-miss human review Excel export, known cases, MHA
exact-name non-merge suggestions, and profile ID stability across refreshes.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from openpyxl import Workbook

from modules.engine.loader import (
    load_eu_csl,
    load_ofac_sdn,
    load_uk_csl,
    load_un_csl,
    load_us_csl,
)
from modules.india.client import IndiaClient

_UN_REF_RE = re.compile(
    r"\b(?:QD|TA|KP|SO|CD|CF|GB|IQ|IR|LY|ML|SS|YE|HT|AQ|AL)[ie]\.\d{2,4}\b",
    re.IGNORECASE,
)
_DOB_YEAR_RE = re.compile(r"\b(19\d{2}|20[0-2]\d)\b")
_DOB_FULL_RE = re.compile(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b")
_NON_ALNUM_RE = re.compile(r"[^\w\s]", re.UNICODE)


def _norm_name(text: str) -> str:
    if not text:
        return ""
    s = unicodedata.normalize("NFKD", text)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = _NON_ALNUM_RE.sub(" ", s.lower())
    return " ".join(s.split())


def _norm_id(val: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", str(val or "")).upper()


def _extract_years_and_dobs(rec: Any) -> Set[str]:
    out: Set[str] = set()
    ent = getattr(rec, "raw_entity", None) or {}
    raw = ent.get("raw_fields") or getattr(rec, "raw_fields", None) or {}
    candidates: List[str] = []
    for k in ("dob", "dobs", "dates_of_birth", "Date of Birth", "DOB", "D.O.B", "D.O.B.", "birthdate", "BIRTH_DATE", "INDIVIDUAL_DATE_OF_BIRTH"):
        v = raw.get(k) or ent.get(k)
        if isinstance(v, list):
            for x in v:
                if isinstance(x, dict):
                    for dk in ("DATE", "YEAR", "NOTE", "birthdate", "year"):
                        if x.get(dk):
                            candidates.append(str(x[dk]))
                elif x:
                    candidates.append(str(x))
        elif isinstance(v, dict):
            for dk in ("DATE", "YEAR", "NOTE", "birthdate", "year"):
                if v.get(dk):
                    candidates.append(str(v[dk]))
        elif v:
            candidates.append(str(v))
    for c in candidates:
        for m in _DOB_FULL_RE.findall(c):
            out.add(f"{m[0]}-{int(m[1]):02d}-{int(m[2]):02d}")
        for d, mo, y in re.findall(r"\b(\d{1,2})[-/](\d{1,2})[-/](19\d{2}|20[0-2]\d)\b", c):
            out.add(f"{y}-{int(mo):02d}-{int(d):02d}")
        for y in _DOB_YEAR_RE.findall(c):
            out.add(y)
    return out


def _dobs_conflict(dobs_a: Set[str], dobs_b: Set[str]) -> bool:
    if not dobs_a or not dobs_b:
        return False
    return not bool(dobs_a & dobs_b)


def _extract_official_xrefs(source: str, rec: Any) -> Dict[str, Set[str]]:
    """Independently extract official cross-references from raw record fields."""
    xrefs: Dict[str, Set[str]] = defaultdict(set)
    ent = getattr(rec, "raw_entity", None) or {}
    rf = ent.get("raw_fields") or getattr(rec, "raw_fields", None) or {}
    sdata = ent.get("sourceData") or {}
    sid = str(getattr(rec, "source_id", "") or "")
    etype = str(getattr(rec, "entity_type", "") or "").lower()

    # Extract own UN reference number strictly from dedicated fields (avoid associate mentions in narrative)
    for k in ("REFERENCE_NUMBER", "UN Reference Number", "un_ref", "unitedNationId"):
        v = rf.get(k) or sdata.get(k)
        if v:
            for m in _UN_REF_RE.findall(str(v)):
                xrefs["un_ref"].add(m.upper())

    for k in ("passport", "Passport", "passport_no"):
        v = rf.get(k) or sdata.get(k)
        if v:
            n = _norm_id(str(v))
            if len(n) >= 5:
                xrefs["passport"].add(n)

    for k in ("imo", "IMO", "imo_number"):
        v = rf.get(k) or sdata.get(k)
        if v:
            n = _norm_id(str(v))
            if re.fullmatch(r"\d{7}", n):
                xrefs["imo"].add(n)

    for k in ("registration_no", "cin", "CIN", "Registration Number"):
        v = rf.get(k) or sdata.get(k)
        if v:
            n = _norm_id(str(v))
            if len(n) >= 5:
                xrefs["registration_no"].add(n)

    if etype in ("aircraft", "airplane"):
        for k in ("tail_number", "registration"):
            v = rf.get(k) or sdata.get(k)
            if v:
                n = _norm_id(str(v))
                if len(n) >= 4:
                    xrefs["tail_number"].add(n)

    # US CSL sourced from OFAC SDN
    if source == "us_csl":
        csl_src = str(rf.get("source") or "").upper()
        if "SDN" in csl_src or "SPECIALLY DESIGNATED NATIONALS" in csl_src:
            alt_id = str(rf.get("alt_id") or rf.get("entity_number") or sid)
            digits = re.sub(r"\D", "", alt_id)
            if digits and len(digits) <= 8:
                xrefs["ofac_sdn_id"].add(digits)
    elif source == "us_ofac_sdn":
        digits = re.sub(r"\D", "", sid)
        if digits and len(digits) <= 8:
            xrefs["ofac_sdn_id"].add(digits)

    return xrefs


def _record_to_hit(source: str, rec: Any) -> Dict[str, Any]:
    ent = dict(getattr(rec, "raw_entity", {}) or {})
    if not ent:
        ent = {
            "sourceList": source,
            "sourceID": str(getattr(rec, "source_id", "")),
            "name": str(getattr(rec, "name", "")),
            "entityType": str(getattr(rec, "entity_type", "organisation")),
            "raw_fields": dict(getattr(rec, "raw_fields", {}) or {}),
        }
    return {
        "source_list": source,
        "source_id": str(getattr(rec, "source_id", "")),
        "primary_name": str(getattr(rec, "name", "")),
        "matched_name": str(getattr(rec, "name", "")),
        "entity_type": str(getattr(rec, "entity_type", "organisation")),
        "tier": "POTENTIAL_MATCH",
        "score": 1.0,
        "program": str(getattr(rec, "program", "") or source),
        "entity": ent,
    }


def _invoke_profile_builder_subprocess(
    results_by_list: Dict[str, Dict[str, Any]],
    history_db_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Black-box subprocess call so this script never imports merge code."""
    script = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from modules.screening.profiles import build_consolidated_profiles\n"
        "payload = json.load(sys.stdin)\n"
        "dbp = Path(payload['db']) if payload.get('db') else None\n"
        "profs = build_consolidated_profiles(payload['results'], history_db_path=dbp)\n"
        "out = []\n"
        "for p in profs:\n"
        "    out.append({\n"
        "        'profile_id': p['profile_id'],\n"
        "        'primary_name': p['primary_name'],\n"
        "        'entity_type': p['entity_type'],\n"
        "        'listed_on': p['listed_on'],\n"
        "        'record_keys': p['record_keys'],\n"
        "        'merge_evidence': p['merge_evidence'],\n"
        "        'dobs': p['dobs'],\n"
        "        'identifiers': p['identifiers'],\n"
        "        'possibly_same_as': p.get('possibly_same_as', []),\n"
        "        'mha_possible_matches': p.get('mha_possible_matches', []),\n"
        "    })\n"
        "json.dump(out, sys.stdout)\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        json.dump({"results": results_by_list, "db": history_db_path}, tf)
        tf_path = tf.name
    try:
        with open(tf_path, "r", encoding="utf-8") as inf:
            proc = subprocess.run(
                [sys.executable, "-c", script],
                stdin=inf,
                capture_output=True,
                text=True,
                cwd=str(ROOT),
                check=True,
            )
        return json.loads(proc.stdout)
    finally:
        try:
            os.unlink(tf_path)
        except OSError:
            pass


def _invoke_screen_subprocess(queries: List[str], data_dir: Path) -> Dict[str, Dict[str, Any]]:
    """Run ScreeningClient + screen_query_all_lists for known cases via subprocess."""
    script = (
        "import json, sys\n"
        "from modules.engine_client.client import ScreeningClient\n"
        "from modules.screening.tiering import screen_query_all_lists\n"
        "from modules.screening.profiles import build_consolidated_profiles\n"
        "payload = json.load(sys.stdin)\n"
        "client = ScreeningClient()\n"
        "out = {}\n"
        "for q in payload['queries']:\n"
        "    res = screen_query_all_lists(query=q, client=client)\n"
        "    profs = build_consolidated_profiles(res)\n"
        "    out[q] = {\n"
        "        'lists_matched': sorted([k for k, v in res.items() if isinstance(v, dict) and (v.get('red_hits') or v.get('orange_hits'))]),\n"
        "        'profile_count': len(profs),\n"
        "        'top_profile': {\n"
        "            'profile_id': profs[0]['profile_id'],\n"
        "            'primary_name': profs[0]['primary_name'],\n"
        "            'listed_on': profs[0]['listed_on'],\n"
        "            'highest_tier': profs[0]['highest_tier'],\n"
        "        } if profs else None,\n"
        "    }\n"
        "json.dump(out, sys.stdout, default=str)\n"
    )
    env = dict(os.environ)
    env["NAUGHTY_RAW_DIR"] = str(data_dir)
    proc = subprocess.run(
        [sys.executable, "-c", script],
        input=json.dumps({"queries": queries}),
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        env=env,
        check=True,
    )
    return json.loads(proc.stdout)


def load_raw_lists(data_dir: Path) -> Dict[str, List[Any]]:
    loaded: Dict[str, List[Any]] = {}
    loaders = [
        ("us_ofac_sdn", data_dir / "us_ofac_sdn.csv", load_ofac_sdn),
        ("us_csl", data_dir / "us_csl.csv", load_us_csl),
        ("uk_csl", data_dir / "uk_csl.csv", load_uk_csl),
        ("eu_csl", data_dir / "eu_csl.xml", load_eu_csl),
        ("un_csl", data_dir / "un_csl.xml", load_un_csl),
    ]
    for src, path, fn in loaders:
        if path.exists():
            recs, _ = fn(path)
            loaded[src] = recs
    return loaded


def run_profile_quality_check(
    data_dir: Path,
    out_xlsx: Path,
    out_json: Path,
    max_xref_groups: int = 450,
) -> Dict[str, Any]:
    raw_lists = load_raw_lists(data_dir)
    if not raw_lists:
        raise RuntimeError(f"No raw list files found in {data_dir}")

    # 1. Build independent answer key from official cross-references
    xref_index: Dict[Tuple[str, str], List[Tuple[str, Any, Set[str]]]] = defaultdict(list)
    by_norm_name: Dict[str, List[Tuple[str, Any, Set[str]]]] = defaultdict(list)
    rec_lookup: Dict[Tuple[str, str], Tuple[Any, Set[str], Dict[str, Set[str]]]] = {}

    for src, recs in raw_lists.items():
        for rec in recs:
            sid = str(getattr(rec, "source_id", "") or "")
            dobs = _extract_years_and_dobs(rec)
            xrefs = _extract_official_xrefs(src, rec)
            rec_lookup[(src, sid)] = (rec, dobs, xrefs)
            for xt, vals in xrefs.items():
                for v in vals:
                    xref_index[(xt, v)].append((src, rec, dobs))
            nn = _norm_name(str(getattr(rec, "name", "") or ""))
            if nn:
                by_norm_name[nn].append((src, rec, dobs))

    # Collect cross-list expected pairs from answer key
    expected_pairs: Dict[Tuple[Tuple[str, str], Tuple[str, str]], str] = {}
    eval_keys: Set[Tuple[str, str]] = set()
    groups_used = 0
    for (xt, val), entries in xref_index.items():
        distinct_sources = {s for s, _, _ in entries}
        if len(distinct_sources) < 2:
            continue
        if groups_used >= max_xref_groups:
            break
        groups_used += 1
        for i in range(len(entries)):
            s1, r1, d1 = entries[i]
            k1 = (s1, str(getattr(r1, "source_id", "")))
            for j in range(i + 1, len(entries)):
                s2, r2, d2 = entries[j]
                if s1 == s2:
                    continue
                if _dobs_conflict(d1, d2):
                    continue
                k2 = (s2, str(getattr(r2, "source_id", "")))
                pair = (k1, k2) if k1 < k2 else (k2, k1)
                expected_pairs[pair] = f"{xt}:{val}"
                eval_keys.add(k1)
                eval_keys.add(k2)

    # Also add near-miss same-name records (including different-DOB pairs)
    near_miss_candidates: List[Tuple[Tuple[str, str], Tuple[str, str], str]] = []
    same_name_diff_dob_pairs: List[Tuple[Tuple[str, str], Tuple[str, str]]] = []
    for nn, entries in by_norm_name.items():
        if len(entries) < 2:
            continue
        for i in range(min(len(entries), 4)):
            s1, r1, d1 = entries[i]
            k1 = (s1, str(getattr(r1, "source_id", "")))
            for j in range(i + 1, min(len(entries), 5)):
                s2, r2, d2 = entries[j]
                if s1 == s2:
                    continue
                k2 = (s2, str(getattr(r2, "source_id", "")))
                pair = (k1, k2) if k1 < k2 else (k2, k1)
                if pair in expected_pairs:
                    continue
                if _dobs_conflict(d1, d2):
                    same_name_diff_dob_pairs.append(pair)
                    if len(same_name_diff_dob_pairs) <= 30:
                        eval_keys.add(k1)
                        eval_keys.add(k2)
                if len(near_miss_candidates) < 150:
                    reason = "conflicting_dob" if _dobs_conflict(d1, d2) else "no_shared_strong_identifier"
                    near_miss_candidates.append((k1, k2, reason))
                    eval_keys.add(k1)
                    eval_keys.add(k2)
        if len(near_miss_candidates) >= 150 and len(same_name_diff_dob_pairs) >= 30:
            break

    # Synthetic same-name different-DOB controls
    synthetic_negatives = [
        ("us_ofac_sdn", "SYN_NEG_1A", "Wei Zhang", "1970-01-01"),
        ("uk_csl", "SYN_NEG_1B", "Wei Zhang", "1985-05-12"),
        ("us_ofac_sdn", "SYN_NEG_2A", "Ivan Petrov", "1965-03-10"),
        ("eu_csl", "SYN_NEG_2B", "Ivan Petrov", "1978-11-22"),
        ("un_csl", "SYN_NEG_3A", "Ali Hassan", "1972-04-01"),
        ("uk_csl", "SYN_NEG_3B", "Ali Hassan", "1989-09-15"),
    ]

    results_by_list: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"red_hits": [], "orange_hits": []})
    for src, sid in sorted(eval_keys):
        rec, _, _ = rec_lookup[(src, sid)]
        results_by_list[src]["red_hits"].append(_record_to_hit(src, rec))

    for src, sid, name, dob in synthetic_negatives:
        results_by_list[src]["red_hits"].append({
            "source_list": src,
            "source_id": sid,
            "primary_name": name,
            "matched_name": name,
            "entity_type": "person",
            "tier": "POTENTIAL_MATCH",
            "score": 1.0,
            "program": src,
            "entity": {
                "sourceList": src,
                "sourceID": sid,
                "name": name,
                "entityType": "person",
                "raw_fields": {"dob": dob},
            },
        })

    # 2. Run consolidation via black-box subprocess
    with tempfile.TemporaryDirectory() as td:
        db1 = str(Path(td) / "hist1.db")
        db2 = str(Path(td) / "hist2.db")
        profiles = _invoke_profile_builder_subprocess(dict(results_by_list), history_db_path=db1)

        # Stability across simulated refresh (shuffled hit order)
        shuffled_results: Dict[str, Dict[str, Any]] = {}
        rng = random.Random(20261218)
        for src, block in results_by_list.items():
            hits_copy = list(block["red_hits"])
            rng.shuffle(hits_copy)
            shuffled_results[src] = {"red_hits": hits_copy, "orange_hits": []}
        profiles_refresh = _invoke_profile_builder_subprocess(shuffled_results, history_db_path=db2)

    # Map record key -> profile_id
    key_to_pid: Dict[Tuple[str, str], str] = {}
    pid_to_profile: Dict[str, Dict[str, Any]] = {}
    for p in profiles:
        pid = p["profile_id"]
        pid_to_profile[pid] = p
        for s, sid in p["record_keys"]:
            key_to_pid[(str(s), str(sid))] = pid

    key_to_pid_refresh: Dict[Tuple[str, str], str] = {}
    for p in profiles_refresh:
        for s, sid in p["record_keys"]:
            key_to_pid_refresh[(str(s), str(sid))] = p["profile_id"]

    stable_count = sum(1 for k, pid in key_to_pid.items() if key_to_pid_refresh.get(k) == pid)
    stability_pct = round(100.0 * stable_count / max(1, len(key_to_pid)), 2)

    # Compute recall per list pair and overall recall/precision
    pair_totals: Dict[str, int] = defaultdict(int)
    pair_hits: Dict[str, int] = defaultdict(int)
    missed_examples: List[Dict[str, str]] = []
    for (k1, k2), evidence in expected_pairs.items():
        lp = "<->".join(sorted([k1[0], k2[0]]))
        pair_totals[lp] += 1
        p1 = key_to_pid.get(k1)
        p2 = key_to_pid.get(k2)
        if p1 and p1 == p2:
            pair_hits[lp] += 1
        elif len(missed_examples) < 10:
            r1 = rec_lookup[k1][0]
            r2 = rec_lookup[k2][0]
            missed_examples.append({
                "pair": lp,
                "key_a": f"{k1[0]}:{k1[1]}",
                "name_a": str(getattr(r1, "name", "")),
                "key_b": f"{k2[0]}:{k2[1]}",
                "name_b": str(getattr(r2, "name", "")),
                "expected_evidence": evidence,
            })

    recall_by_pair = {
        lp: {
            "merged": pair_hits[lp],
            "expected": tot,
            "recall": round(pair_hits[lp] / tot, 4) if tot else 1.0,
        }
        for lp, tot in sorted(pair_totals.items())
    }
    total_expected = sum(pair_totals.values())
    total_merged_expected = sum(pair_hits.values())
    overall_recall = round(total_merged_expected / max(1, total_expected), 4)

    # Precision check: every merged pair in profiles must NOT conflict on DOB,
    # own-UN reference number, or entity type (person vs organisation).
    merged_pairs_total = 0
    wrong_merges: List[Dict[str, str]] = []
    for p in profiles:
        rks = [(str(s), str(sid)) for s, sid in p["record_keys"]]
        if len(rks) < 2:
            continue
        for i in range(len(rks)):
            for j in range(i + 1, len(rks)):
                k1, k2 = (rks[i], rks[j]) if rks[i] < rks[j] else (rks[j], rks[i])
                if k1[0] == k2[0]:
                    continue
                merged_pairs_total += 1
                if k1 in rec_lookup and k2 in rec_lookup:
                    r1, d1, x1 = rec_lookup[k1]
                    r2, d2, x2 = rec_lookup[k2]
                    u1, u2 = x1.get("un_ref", set()), x2.get("un_ref", set())
                    t1 = str(getattr(r1, "entity_type", "") or "").lower()
                    t2 = str(getattr(r2, "entity_type", "") or "").lower()
                    is_mixed_type = (
                        (t1 == "person" and t2 in ("business", "organisation", "organization"))
                        or (t2 == "person" and t1 in ("business", "organisation", "organization"))
                    )
                    if _dobs_conflict(d1, d2):
                        wrong_merges.append({
                            "profile_id": p["profile_id"],
                            "key_a": f"{k1[0]}:{k1[1]}",
                            "key_b": f"{k2[0]}:{k2[1]}",
                            "reason": "conflicting_dob",
                        })
                    elif u1 and u2 and not (u1 & u2):
                        wrong_merges.append({
                            "profile_id": p["profile_id"],
                            "key_a": f"{k1[0]}:{k1[1]}",
                            "key_b": f"{k2[0]}:{k2[1]}",
                            "reason": "conflicting_un_ref",
                        })
                    elif is_mixed_type:
                        wrong_merges.append({
                            "profile_id": p["profile_id"],
                            "key_a": f"{k1[0]}:{k1[1]}",
                            "key_b": f"{k2[0]}:{k2[1]}",
                            "reason": "mixed_person_organisation",
                        })

    largest_cluster_size = max((len(p["record_keys"]) for p in profiles), default=0)

    precision = round((merged_pairs_total - len(wrong_merges)) / max(1, merged_pairs_total), 4)

    # Same-name / different-DOB test
    same_name_merged = 0
    for idx in range(0, len(synthetic_negatives), 2):
        s1, id1, _, _ = synthetic_negatives[idx]
        s2, id2, _, _ = synthetic_negatives[idx + 1]
        if key_to_pid.get((s1, id1)) == key_to_pid.get((s2, id2)):
            same_name_merged += 1
    for k1, k2 in same_name_diff_dob_pairs[:30]:
        if key_to_pid.get(k1) and key_to_pid.get(k1) == key_to_pid.get(k2):
            same_name_merged += 1

    # 3. Export 200 merged profiles + 100 near-miss pairs to Excel
    out_xlsx.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws_m = wb.active
    ws_m.title = "Merged_Profiles_200"
    ws_m.append([
        "profile_id", "primary_name", "entity_type", "listed_on",
        "record_keys", "merge_evidence", "dobs", "identifiers", "review_decision",
    ])
    merged_profs = [p for p in profiles if len(p["record_keys"]) >= 2][:200]
    for p in merged_profs:
        ws_m.append([
            p["profile_id"],
            p["primary_name"],
            p["entity_type"],
            ", ".join(p["listed_on"]),
            "; ".join(f"{s}:{sid}" for s, sid in p["record_keys"]),
            json.dumps(p["merge_evidence"]),
            ", ".join(p["dobs"]),
            "; ".join(f"{x['type']}:{x['value']}" for x in p["identifiers"][:5]),
            "",  # reviewer fills: same / different / unsure
        ])

    ws_n = wb.create_sheet("Near_Miss_Pairs_100")
    ws_n.append([
        "pair_id", "list_a", "id_a", "name_a", "dob_a",
        "list_b", "id_b", "name_b", "dob_b", "reason_not_merged", "review_decision",
    ])
    near_miss_written = 0
    for k1, k2, reason in near_miss_candidates:
        if near_miss_written >= 100:
            break
        if key_to_pid.get(k1) == key_to_pid.get(k2):
            continue
        r1, d1, _ = rec_lookup[k1]
        r2, d2, _ = rec_lookup[k2]
        near_miss_written += 1
        ws_n.append([
            f"NM-{near_miss_written:03d}",
            k1[0], k1[1], str(getattr(r1, "name", "")), ", ".join(sorted(d1)),
            k2[0], k2[1], str(getattr(r2, "name", "")), ", ".join(sorted(d2)),
            reason,
            "",  # reviewer fills: same / different / unsure
        ])
    wb.save(out_xlsx)

    # 4. Known cases
    known_queries = ["Hafiz Saeed", "Aeroflot", "Sberbank", "HAMAS", "Nayara Energy", "Mahan Air"]
    known_results = _invoke_screen_subprocess(known_queries, data_dir=data_dir)

    # 5. MHA exact-name non-merge & "possibly the same as <profile>"
    mha_client = IndiaClient()
    mha_records: List[Tuple[str, Any]] = []
    for attr, src_name in (
        ("fourth_schedule", "mha_fourth_schedule"),
        ("first_schedule", "mha_first_schedule"),
        ("unlawful_associations", "mha_unlawful_associations"),
    ):
        block = getattr(mha_client, attr, {}) or {}
        for r in block.get("entities", []) or []:
            mha_records.append((src_name, r))

    mha_eval_results: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"red_hits": [], "orange_hits": []})
    mha_exact_matches = 0
    for mha_src, mrec in mha_records:
        mname = str(mrec.get("name") or "")
        mnorm = _norm_name(mname)
        msid = str(mrec.get("id") or mrec.get("serial_no") or mnorm[:24])
        mha_eval_results[mha_src]["red_hits"].append({
            "source_list": mha_src,
            "source_id": msid,
            "primary_name": mname,
            "matched_name": mname,
            "entity_type": "person" if "fourth" in mha_src else "organisation",
            "tier": "POTENTIAL_MATCH",
            "score": 1.0,
            "program": "India MHA UAPA",
            "entity": {"sourceList": mha_src, "sourceID": msid, "name": mname},
        })
        if mnorm in by_norm_name:
            mha_exact_matches += 1
            for gsrc, grec, _ in by_norm_name[mnorm][:3]:
                mha_eval_results[gsrc]["red_hits"].append(_record_to_hit(gsrc, grec))

    mha_profiles = _invoke_profile_builder_subprocess(dict(mha_eval_results)) if mha_records else []
    mha_merged_with_global = sum(
        1 for p in mha_profiles
        if any(s.startswith("mha") for s, _ in p["record_keys"])
        and any(not s.startswith("mha") for s, _ in p["record_keys"])
    )
    mha_suggestions_count = sum(len(p.get("possibly_same_as") or []) for p in mha_profiles)

    report = {
        "data_dir": str(data_dir),
        "raw_record_counts": {k: len(v) for k, v in raw_lists.items()},
        "answer_key_expected_pairs": total_expected,
        "answer_key_merged_pairs": total_merged_expected,
        "overall_recall": overall_recall,
        "recall_by_list_pair": recall_by_pair,
        "precision": precision,
        "merged_pairs_evaluated": merged_pairs_total,
        "largest_cluster_size": largest_cluster_size,
        "wrong_merges_count": len(wrong_merges),
        "wrong_merges": wrong_merges[:10],
        "missed_merges_examples": missed_examples,
        "same_name_different_dob_merged": same_name_merged,
        "human_sample": {
            "path": str(out_xlsx),
            "merged_profiles_exported": len(merged_profs),
            "near_miss_pairs_exported": near_miss_written,
        },
        "known_cases": known_results,
        "mha": {
            "mha_records_loaded": len(mha_records),
            "exact_name_matches_vs_global": mha_exact_matches,
            "mha_merged_with_global": mha_merged_with_global,
            "possibly_same_as_suggestions": mha_suggestions_count,
        },
        "stability": {
            "records_checked": len(key_to_pid),
            "unchanged_across_refresh": stable_count,
            "stability_pct": stability_pct,
        },
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Independent profile quality check (Part D)")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data" / "raw")
    parser.add_argument("--out-xlsx", type=Path, default=ROOT / "deliverables" / "profile_quality" / "PROFILE_SAMPLE.xlsx")
    parser.add_argument("--out-json", type=Path, default=ROOT / "deliverables" / "profile_quality" / "profile_quality_report.json")
    parser.add_argument("--max-xref-groups", type=int, default=450)
    args = parser.parse_args()

    report = run_profile_quality_check(
        data_dir=args.data_dir,
        out_xlsx=args.out_xlsx,
        out_json=args.out_json,
        max_xref_groups=args.max_xref_groups,
    )
    print(f"Answer-key recall: {report['answer_key_merged_pairs']}/{report['answer_key_expected_pairs']} ({report['overall_recall']*100:.2f}%)")
    print(f"Precision: {report['precision']*100:.2f}% (wrong_merges={report['wrong_merges_count']}, largest_cluster_size={report['largest_cluster_size']})")
    print(f"Same-name/different-DOB merged: {report['same_name_different_dob_merged']}")
    print(f"Human sample: {report['human_sample']['merged_profiles_exported']} merged + {report['human_sample']['near_miss_pairs_exported']} near-miss -> {report['human_sample']['path']}")
    print(f"MHA: loaded={report['mha']['mha_records_loaded']}, exact_global_matches={report['mha']['exact_name_matches_vs_global']}, merged_with_global={report['mha']['mha_merged_with_global']}, suggestions={report['mha']['possibly_same_as_suggestions']}")
    print(f"Stability: {report['stability']['unchanged_across_refresh']}/{report['stability']['records_checked']} ({report['stability']['stability_pct']}%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
