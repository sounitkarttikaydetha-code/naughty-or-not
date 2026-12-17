#!/usr/bin/env python3
"""Run the 1,000-query benchmark set through the real UI screening path.

Writes per-query results to reviews/query_set_results.csv and prints
computed summary statistics across categories A-F and Sampled_129.
"""

from __future__ import annotations

import csv
import math
import re
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from modules.aviation.client import AviationClient
from modules.engine.engine import PythonEngine
from modules.india.client import IndiaClient
from modules.screening.country import CountryEngine
from modules.screening.tiering import (
    TIER_BELOW_THRESHOLD,
    TIER_POSSIBLE_MATCH,
    TIER_POTENTIAL_MATCH,
    mha_source_name,
    screen_query_all_lists,
    tier_india_results,
)

QUERY_SET_PATH = ROOT / "tests" / "query_set" / "RANDOM_QUERY_SET_v1.csv"
RESULTS_CSV_PATH = ROOT / "reviews" / "query_set_results.csv"

PARENT_PREFIX_RE = re.compile(
    r"^(?:one-character typo of|dropped legal form of|word swap of|transliteration of)\s+",
    re.IGNORECASE,
)


def _normalize_query_type(search_type: str) -> Optional[str]:
    st = (search_type or "").strip()
    if not st or st.lower() in {"any", "all", "country", "aircraft"}:
        return None
    return st


def _extract_hit_fields(hit: Dict[str, Any]) -> Tuple[str, str, float, str]:
    sid = str(hit.get("source_id") or hit.get("sourceID") or hit.get("id") or "")
    name = str(hit.get("primary_name") or hit.get("matched_name") or hit.get("name") or "")
    try:
        score = float(hit.get("score") or 0.0)
    except (TypeError, ValueError):
        score = 0.0
    tier = str(hit.get("tier") or "")
    return sid, name, score, tier


def _summarize_list_results(
    results_by_list: Dict[str, Dict[str, Any]],
) -> Tuple[str, str, str, str, float, int, int, int, List[str]]:
    red_total = 0
    orange_total = 0
    info_total = 0
    best_overall: Optional[Tuple[int, float, str, str, str, str]] = None
    all_hit_ids: List[str] = []
    seen_ids: set[str] = set()

    tier_rank = {"LIKELY": 3, "POSSIBLE": 2, "INFO": 1}

    for list_name, data in results_by_list.items():
        reds = list(data.get("red_hits") or [])
        oranges = list(data.get("orange_hits") or [])
        infos = list(data.get("info_hits") or [])
        red_total += len(reds)
        orange_total += len(oranges)
        info_total += len(infos)

        for bucket in (reds, oranges, infos):
            for h in bucket:
                sid, name, score, tier = _extract_hit_fields(h)
                if sid and sid not in seen_ids:
                    seen_ids.add(sid)
                    all_hit_ids.append(sid)
                rank = tier_rank.get(tier.upper(), 0)
                cand = (rank, score, list_name, sid, name, tier)
                if best_overall is None or (cand[0], cand[1]) > (best_overall[0], best_overall[1]):
                    best_overall = cand

        bh = data.get("best_hit")
        if bh:
            sid, name, score, tier = _extract_hit_fields(bh)
            if sid and sid not in seen_ids:
                seen_ids.add(sid)
                all_hit_ids.append(sid)
            rank = tier_rank.get(tier.upper(), 0)
            cand = (rank, score, list_name, sid, name, tier)
            if best_overall is None or (cand[0], cand[1]) > (best_overall[0], best_overall[1]):
                best_overall = cand

    if red_total > 0:
        overall_tier = "LIKELY"
    elif orange_total > 0:
        overall_tier = "POSSIBLE"
    elif info_total > 0:
        overall_tier = "INFO"
    else:
        overall_tier = "CLEAR"

    if best_overall is not None:
        _, top_score, top_src, top_id, top_name, _ = best_overall
    else:
        top_src, top_id, top_name, top_score = "", "", "", 0.0

    return (
        overall_tier,
        top_src,
        top_id,
        top_name,
        round(top_score, 4),
        red_total,
        orange_total,
        info_total,
        all_hit_ids,
    )


def _extract_parent_query(note: str) -> str:
    txt = (note or "").strip()
    return PARENT_PREFIX_RE.sub("", txt).strip()


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1))
    return ordered[idx]


def _mha_source_name(match_rec: Dict[str, Any]) -> str:
    return mha_source_name(match_rec)


def _merge_india_results(
    list_res: Dict[str, Dict[str, Any]],
    in_res: Dict[str, Any],
    query: str = "",
    query_type: Optional[str] = None,
    identifiers: Optional[List[str]] = None,
) -> None:
    if query:
        tiered = tier_india_results(
            query=query,
            india_res=in_res,
            query_type=query_type,
            identifiers=identifiers,
        )
        for h in tiered.get("hits") or []:
            src = str(h.get("source_list") or "in_mha_first_schedule")
            raw_tier = h.get("tier")
            if raw_tier == TIER_POTENTIAL_MATCH:
                tier_label, bucket_key = "LIKELY", "red_hits"
            elif raw_tier == TIER_POSSIBLE_MATCH:
                tier_label, bucket_key = "POSSIBLE", "orange_hits"
            elif raw_tier == TIER_BELOW_THRESHOLD:
                tier_label, bucket_key = "INFO", "info_hits"
            else:
                continue
            hit = {
                "source_id": h.get("source_id") or "",
                "primary_name": h.get("primary_name") or "",
                "matched_name": h.get("matched_name") or "",
                "score": float(h.get("score") or 0.0),
                "tier": tier_label,
                "source_list": src,
                "program": h.get("program") or "",
                "reason": h.get("reason") or "",
            }
            entry = list_res.setdefault(
                src, {"red_hits": [], "orange_hits": [], "info_hits": [], "best_hit": None}
            )
            entry[bucket_key].append(hit)
            if entry["best_hit"] is None or hit["score"] > float(entry["best_hit"].get("score") or 0.0):
                entry["best_hit"] = hit
        return

    in_tier = str(in_res.get("tier") or "NO_MATCH")
    if in_tier not in {"POTENTIAL_MATCH", "POSSIBLE_MATCH_REVIEW"}:
        return
    tier_label = "LIKELY" if in_tier == "POTENTIAL_MATCH" else "POSSIBLE"
    bucket_key = "red_hits" if in_tier == "POTENTIAL_MATCH" else "orange_hits"
    for m in in_res.get("matches") or []:
        src = _mha_source_name(m)
        hit = {
            "source_id": m.get("id") or "",
            "primary_name": m.get("listed_name") or "",
            "matched_name": m.get("matched_name") or "",
            "score": float(m.get("score") or 0.0),
            "tier": tier_label,
            "source_list": src,
            "program": m.get("schedule") or "",
        }
        entry = list_res.setdefault(
            src, {"red_hits": [], "orange_hits": [], "info_hits": [], "best_hit": None}
        )
        entry[bucket_key].append(hit)
        if entry["best_hit"] is None or hit["score"] > float(entry["best_hit"].get("score") or 0.0):
            entry["best_hit"] = hit


def run_benchmark() -> int:
    with QUERY_SET_PATH.open("r", encoding="utf-8", newline="") as f:
        queries = list(csv.DictReader(f))

    eng = PythonEngine()
    aviation = AviationClient()
    country_eng = CountryEngine()
    india_client = IndiaClient()

    out_rows: List[Dict[str, Any]] = []
    timings_ms: List[float] = []
    crashes = 0

    for row in queries:
        qid = row["id"]
        query = row["query"]
        search_type = row["search_type"]
        category = row["category"]
        expected = row["expected"]
        note = row["note"]

        t0 = time.perf_counter()
        err_msg = ""
        overall_tier = "CLEAR"
        top_source = ""
        top_source_id = ""
        top_name = ""
        top_score = 0.0
        red_count = 0
        orange_count = 0
        info_count = 0
        all_hit_ids: List[str] = []
        extra_detail = ""

        try:
            if search_type.strip().lower() == "country":
                cres = country_eng.screen_country(query)
                tier_val = str(cres.get("overall_tier") or cres.get("tier") or "CLEAR")
                overall_tier = tier_val.upper()
                top_source = "country_engine"
                top_name = str(cres.get("country") or query)
                regimes_data = cres.get("regimes_data") or {}
                active_regimes = [
                    k for k in ("us_sanctions", "uk_sanctions", "eu_sanctions", "un_sanctions")
                    if str((regimes_data.get(k) or {}).get("type") or "").strip().lower() not in {"", "none"}
                ]
                fatf = cres.get("fatf_finding") or "CLEAR"
                eu_air = cres.get("eu_banned_airlines_count", 0)
                extra_detail = f"regimes={len(active_regimes)};fatf={fatf};eu_air={eu_air}"
            elif search_type.strip().lower() == "aircraft":
                ares = aviation.check_aircraft(registration=query)
                list_res = screen_query_all_lists(
                    query,
                    client=eng,
                    query_type="Aircraft",
                    enable_transliteration=True,
                )
                (
                    overall_tier,
                    top_source,
                    top_source_id,
                    top_name,
                    top_score,
                    red_count,
                    orange_count,
                    info_count,
                    all_hit_ids,
                ) = _summarize_list_results(list_res)
                av_tier = str(ares.get("tier") or "CLEAR").upper()
                if av_tier not in {"CLEAR", "UNKNOWN", ""}:
                    extra_detail = f"aviation={av_tier}:{ares.get('finding', '')}"
                    if overall_tier == "CLEAR":
                        overall_tier = av_tier
                        top_source = "aviation_bis"
                        top_name = query
            else:
                q_type = _normalize_query_type(search_type)
                imo_m = re.findall(r"\bIMO\s*\d{7}\b", query, flags=re.IGNORECASE)
                id_vals = imo_m if imo_m else None
                list_res = screen_query_all_lists(
                    query,
                    client=eng,
                    query_type=q_type,
                    enable_transliteration=True,
                    identifiers=id_vals,
                )
                in_type = (
                    "INDIVIDUAL"
                    if q_type and q_type.lower() == "person"
                    else ("ALL" if q_type is None else "ORGANIZATION")
                )
                in_res = india_client.screen(query, search_type=in_type)
                _merge_india_results(list_res, in_res, query=query, query_type=q_type, identifiers=id_vals)
                (
                    overall_tier,
                    top_source,
                    top_source_id,
                    top_name,
                    top_score,
                    red_count,
                    orange_count,
                    info_count,
                    all_hit_ids,
                ) = _summarize_list_results(list_res)
        except Exception as exc:
            crashes += 1
            err_msg = f"{type(exc).__name__}: {exc}"
            overall_tier = "ERROR"

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        timings_ms.append(elapsed_ms)

        out_rows.append(
            {
                "id": qid,
                "query": query,
                "search_type": search_type,
                "category": category,
                "expected": expected,
                "expected_record_ids": row.get("expected_record_ids", ""),
                "note": note,
                "overall_tier": overall_tier,
                "top_source": top_source,
                "top_source_id": top_source_id,
                "top_record_id": top_source_id,
                "per_list_record_ids": ";".join(
                    f"{s}:{lr['best_hit'].get('record_id') or lr['best_hit'].get('source_id') or ''}"
                    for s, lr in (list_res or {}).items()
                    if isinstance(lr, dict) and lr.get("best_hit")
                ) if not err_msg and search_type != "Country" else "",
                "top_name": top_name,
                "top_score": top_score,
                "red_count": red_count,
                "orange_count": orange_count,
                "info_count": info_count,
                "all_hit_ids": "|".join(all_hit_ids),
                "elapsed_ms": elapsed_ms,
                "extra_detail": extra_detail,
                "error": err_msg,
            }
        )

    RESULTS_CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(out_rows[0].keys())
    with RESULTS_CSV_PATH.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(out_rows)

    # Index A_known_listed by normalized query string for B comparison
    # B4: A hit counts only if an expected_record_ids entry is returned (when specified).
    a_rows = [r for r in out_rows if r["category"] == "A_known_listed"]
    a_by_query: Dict[str, Dict[str, Any]] = {r["query"].strip().lower(): r for r in a_rows}
    a_hits: List[Dict[str, Any]] = []
    a_misses: List[Dict[str, Any]] = []
    for r in a_rows:
        tier_ok = r["overall_tier"] in {"LIKELY", "POSSIBLE"}
        exp_ids = set(filter(None, (r.get("expected_record_ids") or "").split("|")))
        got_ids = set(filter(None, (r.get("all_hit_ids") or "").split("|")))
        id_ok = bool(exp_ids & got_ids) if exp_ids else True
        if tier_ok and id_ok:
            a_hits.append(r)
        else:
            a_misses.append(r)

    b_rows = [r for r in out_rows if r["category"].startswith("B_variant_")]
    b_same = 0
    b_misses: List[Tuple[Dict[str, Any], str]] = []
    for r in b_rows:
        parent_q = _extract_parent_query(r["note"]).lower()
        parent = a_by_query.get(parent_q)
        r_ids = set(filter(None, r["all_hit_ids"].split("|")))
        if parent and (parent.get("all_hit_ids") or parent.get("top_source_id")):
            parent_ids = set(filter(None, (parent.get("all_hit_ids") or "").split("|")))
            if parent.get("top_source_id"):
                parent_ids.add(parent["top_source_id"])
            matched_same = bool(parent_ids & r_ids) and r["overall_tier"] in {"LIKELY", "POSSIBLE"}
        else:
            matched_same = r["overall_tier"] in {"LIKELY", "POSSIBLE"}
        if matched_same:
            b_same += 1
        else:
            b_misses.append((r, parent["top_source_id"] if parent else ""))

    cd_rows = [r for r in out_rows if r["category"] in {"C_clean_control", "D_synthetic_random"}]
    cd_likely = [r for r in cd_rows if r["overall_tier"] == "LIKELY"]
    cd_possible_counts = [int(r["orange_count"]) for r in cd_rows]
    cd_possible_rows = [r for r in cd_rows if r["overall_tier"] == "POSSIBLE"]

    e_rows = [r for r in out_rows if r["category"].startswith("E_")]
    f_rows = [r for r in out_rows if r["category"] == "F_edge_case"]
    f_listed_clear = [
        r for r in f_rows if "never false CLEAR for listed" in r["expected"] and r["overall_tier"] == "CLEAR"
    ]

    s_rows = [r for r in out_rows if r["category"] == "Sampled_129"]
    s_hits = [
        r for r in s_rows if r["expected"] and r["expected"] in set(filter(None, r["all_hit_ids"].split("|")))
    ]
    s_misses = [
        r for r in s_rows if not r["expected"] or r["expected"] not in set(filter(None, r["all_hit_ids"].split("|")))
    ]
    s_exact = [r for r in s_rows if "variant=exact" in r["note"]]
    s_exact_hits = [
        r for r in s_exact if r["expected"] in set(filter(None, r["all_hit_ids"].split("|")))
    ]
    s_mut = [r for r in s_rows if "variant=exact" not in r["note"]]
    s_mut_hits = [
        r for r in s_mut if r["expected"] in set(filter(None, r["all_hit_ids"].split("|")))
    ]

    med_ms = statistics.median(timings_ms) if timings_ms else 0.0
    p95_ms = _percentile(timings_ms, 0.95)
    max_ms = max(timings_ms) if timings_ms else 0.0

    print(f"Total queries: {len(out_rows)} | Crashes: {crashes}")
    print(
        f"A_known_listed: {len(a_hits)}/{len(a_rows)} ({len(a_hits)/len(a_rows)*100:.1f}%) "
        f"[LIKELY={sum(1 for r in a_rows if r['overall_tier']=='LIKELY')}, "
        f"POSSIBLE={sum(1 for r in a_rows if r['overall_tier']=='POSSIBLE')}, "
        f"MISS={len(a_misses)}]"
    )
    for m in a_misses:
        print(
            f"  A_MISS id={m['id']} query={m['query']!r} tier={m['overall_tier']} "
            f"top=({m['top_source']}:{m['top_source_id']} {m['top_name']!r} {m['top_score']}) "
            f"[needs official check]"
        )

    print(f"B_variants: {b_same}/{len(b_rows)} ({b_same/len(b_rows)*100:.1f}%) same-record match; misses={len(b_misses)}")
    for r, p_id in b_misses[:25]:
        print(
            f"  B_MISS id={r['id']} cat={r['category']} query={r['query']!r} "
            f"parent_id={p_id} got=({r['overall_tier']} {r['top_source_id']} {r['top_name']!r} {r['top_score']})"
        )

    print(
        f"C+D clean/random ({len(cd_rows)}): LIKELY={len(cd_likely)}, "
        f"POSSIBLE_queries={len(cd_possible_rows)}, "
        f"avg_orange_hits={sum(cd_possible_counts)/len(cd_rows):.3f}"
    )
    for r in cd_likely:
        print(
            f"  CD_LIKELY id={r['id']} cat={r['category']} query={r['query']!r} "
            f"hit=({r['top_source']}:{r['top_source_id']} {r['top_name']!r} {r['top_score']})"
        )

    print(f"E probes ({len(e_rows)}):")
    for r in e_rows:
        print(
            f"  E id={r['id']} cat={r['category']} query={r['query']!r} "
            f"tier={r['overall_tier']} top={r['top_source']}:{r['top_name']!r} {r['extra_detail']}"
        )

    print(f"F_edge_case ({len(f_rows)}): crashes={crashes}, false_clear_on_listed={len(f_listed_clear)}")
    for r in f_listed_clear:
        print(f"  F_CLEAR id={r['id']} query={r['query']!r}")

    print(
        f"Sampled_129: {len(s_hits)}/{len(s_rows)} ({len(s_hits)/len(s_rows)*100:.1f}%) "
        f"[exact={len(s_exact_hits)}/{len(s_exact)}, mutated={len(s_mut_hits)}/{len(s_mut)}, misses={len(s_misses)}]"
    )
    for r in s_misses:
        print(
            f"  S_MISS id={r['id']} query={r['query']!r} expected_id={r['expected']} "
            f"got=({r['overall_tier']} {r['top_source_id']} {r['top_name']!r} {r['top_score']}) note={r['note']}"
        )

    print(f"Timing (ms): median={med_ms:.2f}, p95={p95_ms:.2f}, max={max_ms:.2f}")
    return 0 if crashes == 0 else 1


if __name__ == "__main__":
    raise SystemExit(run_benchmark())
