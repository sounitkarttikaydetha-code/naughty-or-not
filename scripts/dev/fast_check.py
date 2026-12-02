#!/usr/bin/env python3
"""Fast-check baseline & diff tool for T21.

Covers:
  - Golden set (21) + 19 Agreed Queries delta (1) + 29 Independent Check delta (8)
  - 50 queries sampled from tests/query_set/RANDOM_QUERY_SET_v1.csv (seed=20261202, stratified across categories)
  - On --save-baseline, also embeds the Part 0 1,000-query results from reviews/query_set_results.csv.
"""

from __future__ import annotations

import csv
import json
import random
import re
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modules.aviation.client import AviationClient
from modules.engine.engine import PythonEngine
from modules.india.client import IndiaClient
from modules.screening.country import CountryEngine
from modules.screening.tiering import screen_query_all_lists
from scripts.dev.build_baseline import QUERIES as BASELINE_QUERIES
from scripts.run_query_set import _merge_india_results, _normalize_query_type, _summarize_list_results

QUERY_SET_PATH = ROOT / "tests" / "query_set" / "RANDOM_QUERY_SET_v1.csv"
FULL_RESULTS_CSV = ROOT / "reviews" / "query_set_results.csv"


def _sample_50_stratified(seed: int = 20261202) -> List[Dict[str, str]]:
    with QUERY_SET_PATH.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    by_cat: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for r in rows:
        by_cat[r["category"]].append(r)
    rng = random.Random(seed)
    sampled: List[Dict[str, str]] = []
    # Pick at least 1 from every category first, then fill to 50 proportionally
    cats = sorted(by_cat.keys())
    for c in cats:
        pool = list(by_cat[c])
        rng.shuffle(pool)
        if pool:
            sampled.append(pool[0])
    seen_ids = {r["id"] for r in sampled}
    remaining = [r for r in rows if r["id"] not in seen_ids]
    rng.shuffle(remaining)
    sampled.extend(remaining[: max(0, 50 - len(sampled))])
    return sampled[:50]


def _run_one_query(
    query: str,
    search_type: str,
    eng: PythonEngine,
    ic: IndiaClient,
    av: AviationClient,
    ce: CountryEngine,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    st_low = (search_type or "").strip().lower()
    if st_low == "country":
        cres = ce.screen_country(query)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "overall_tier": str(cres.get("overall_tier") or "CLEAR").upper(),
            "top_source": "country_engine",
            "top_source_id": "",
            "top_score": 0.0,
            "reason": str(cres.get("fatf_finding") or ""),
            "all_hit_ids": [],
            "per_list": {},
            "elapsed_ms": elapsed_ms,
        }

    q_type = _normalize_query_type(search_type)
    imo_m = re.findall(r"\bIMO\s*\d{7}\b", query, flags=re.IGNORECASE)
    id_vals = imo_m if imo_m else None
    lr = screen_query_all_lists(
        query,
        client=eng,
        query_type="Aircraft" if st_low == "aircraft" else q_type,
        enable_transliteration=True,
        identifiers=id_vals,
    )
    if st_low != "aircraft":
        in_type = "INDIVIDUAL" if q_type and q_type.lower() == "person" else ("ALL" if q_type is None else "ORGANIZATION")
        ir = ic.screen(query, search_type=in_type)
        _merge_india_results(lr, ir, query=query, query_type=q_type, identifiers=id_vals)

    tier, top_src, top_id, _, top_score, _, _, _, all_ids = _summarize_list_results(lr)
    top_reason = ""
    per_list: Dict[str, Dict[str, Any]] = {}
    for src, data in sorted(lr.items()):
        bh = data.get("best_hit") or {}
        per_list[src] = {
            "tier": bh.get("tier") or "",
            "source_id": str(bh.get("source_id") or ""),
            "score": round(float(bh.get("score") or 0.0), 4),
            "reason": str(bh.get("reason") or ""),
        }
        if src == top_src:
            top_reason = str(bh.get("reason") or "")

    if st_low == "aircraft":
        ares = av.check_aircraft(registration=query)
        av_tier = str(ares.get("tier") or "CLEAR").upper()
        if av_tier not in {"CLEAR", "UNKNOWN", ""} and tier == "CLEAR":
            tier = av_tier
            top_src = "aviation_bis"

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "overall_tier": tier,
        "top_source": top_src,
        "top_source_id": str(top_id),
        "top_score": round(float(top_score), 4),
        "reason": top_reason,
        "all_hit_ids": all_ids,
        "per_list": per_list,
        "elapsed_ms": elapsed_ms,
    }


def run_fast_check() -> Dict[str, Any]:
    eng = PythonEngine()
    ic = IndiaClient()
    av = AviationClient()
    ce = CountryEngine()

    golden_29_19 = [
        (q, qt, grp)
        for q, qt, grp in BASELINE_QUERIES
        if grp in {"golden_set", "19_agreed", "29_independent"}
    ]
    fast_items: Dict[str, Any] = {}
    for q, qt, grp in golden_29_19:
        key = f"{grp}::{qt}::{q}"
        fast_items[key] = _run_one_query(q, qt, eng, ic, av, ce)

    sample_50 = _sample_50_stratified(seed=20261202)
    sample_items: Dict[str, Any] = {}
    for row in sample_50:
        key = f"sample50::{row['id']}::{row['category']}::{row['query']}"
        sample_items[key] = _run_one_query(row["query"], row["search_type"], eng, ic, av, ce)

    return {
        "golden_29_19_count": len(fast_items),
        "golden_29_19": fast_items,
        "sample_50_count": len(sample_items),
        "sample_50": sample_items,
    }


def main() -> None:
    if len(sys.argv) < 3:
        print("Usage: fast_check.py [--save-baseline|--verify] <path.json>")
        sys.exit(2)
    mode, target = sys.argv[1], Path(sys.argv[2])

    res = run_fast_check()
    if mode == "--save-baseline":
        full_rows = []
        if FULL_RESULTS_CSV.is_file():
            with FULL_RESULTS_CSV.open("r", encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    full_rows.append({
                        "id": r["id"],
                        "query": r["query"],
                        "category": r["category"],
                        "overall_tier": r["overall_tier"],
                        "top_source": r["top_source"],
                        "top_source_id": r["top_source_id"],
                        "top_score": r["top_score"],
                        "all_hit_ids": r["all_hit_ids"],
                        "elapsed_ms": r["elapsed_ms"],
                    })
        res["full_1000_count"] = len(full_rows)
        res["full_1000"] = full_rows
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(res, indent=2), encoding="utf-8")
        print(f"Saved baseline to {target} (golden_29_19={res['golden_29_19_count']}, sample_50={res['sample_50_count']}, full_1000={res['full_1000_count']})")
    elif mode == "--verify":
        base = json.loads(target.read_text(encoding="utf-8"))
        diffs: List[str] = []
        for section in ("golden_29_19", "sample_50"):
            for k, exp in base[section].items():
                got = res[section].get(k)
                if not got:
                    diffs.append(f"MISSING {k}")
                    continue
                for fld in ("overall_tier", "top_source_id", "top_score", "reason", "all_hit_ids"):
                    if got.get(fld) != exp.get(fld):
                        diffs.append(f"{k} [{fld}]: expected {exp.get(fld)!r}, got {got.get(fld)!r}")
        print(f"Fast-check diff count: {len(diffs)}")
        for d in diffs[:20]:
            print("  DIFF:", d)
        if diffs:
            sys.exit(1)
    else:
        print(f"Unknown mode: {mode}")
        sys.exit(2)


if __name__ == "__main__":
    main()
