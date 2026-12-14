"""
Fast-Check Results Parity Verification for Canary v2 vs stable v1.2.12.
Runs the fast-check set (golden set, 19 agreed queries, 29 independent queries,
and 50 stratified sampled queries with seed=20261202) through the Canary Service API
(/api/v1/screen and /api/v1/country) and verifies exact parity on tiers, record IDs,
raw scores (4 decimal places), reason codes, and all hit IDs.
"""
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from starlette.testclient import TestClient

from canary.adapters.identity.oidc_client import MockOIDCProvider
from canary.interfaces.api.app import app

BASELINE_PATH = PROJECT_ROOT / "reviews" / "fast_check_v1212.json"

client = TestClient(app)
mock_idp = MockOIDCProvider()
token = mock_idp.issue_token("screener_parity", ["Screener"])
headers = {"Authorization": f"Bearer {token}"}


def _load_or_compute_baseline() -> Dict[str, Any]:
    if BASELINE_PATH.is_file() and "lists_snapshot" not in os.environ.get("NAUGHTY_RAW_DIR", ""):
        return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    from scripts.dev.fast_check import run_fast_check
    return run_fast_check()


def _parse_fast_check_key(section: str, key: str):
    parts = key.split("::")
    if section == "golden_29_19":
        # format: grp::qt::query
        grp, qt = parts[0], parts[1]
        query = "::".join(parts[2:])
        return query, qt, grp
    # sample_50 format: sample50::id::category::query
    qid, cat = parts[1], parts[2]
    query = "::".join(parts[3:])
    return query, cat, f"sample50:{qid}"


def _lookup_sample_search_types() -> Dict[str, str]:
    import csv
    csv_path = PROJECT_ROOT / "tests" / "query_set" / "RANDOM_QUERY_SET_v1.csv"
    out: Dict[str, str] = {}
    if csv_path.is_file():
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                out[r["id"]] = r["search_type"]
    return out


def run_parity() -> Dict[str, Any]:
    baseline = _load_or_compute_baseline()
    sample_types = _lookup_sample_search_types()

    total_queries = 0
    tier_diffs = 0
    score_diffs = 0
    record_id_diffs = 0
    reason_diffs = 0
    mismatches = []

    t0 = time.perf_counter()

    for section in ("golden_29_19", "sample_50"):
        entries = baseline.get(section, {})
        for key, exp in entries.items():
            total_queries += 1
            query, qt_or_cat, label = _parse_fast_check_key(section, key)
            if section == "sample_50":
                qid = key.split("::")[1]
                search_type = sample_types.get(qid, "All")
            else:
                search_type = qt_or_cat

            if search_type.strip().lower() == "country":
                resp = client.post("/api/v1/country", json={"country": query}, headers=headers)
                assert resp.status_code == 200, f"Country API returned {resp.status_code} for {query!r}"
                got_data = resp.json()
                got_tier = str(got_data.get("overall_tier") or "CLEAR").upper()
                got_id = ""
                got_score = 0.0
                got_reason = str((got_data.get("details") or {}).get("fatf_finding") or "")
                got_all_ids = []
            else:
                resp = client.post(
                    "/api/v1/screen",
                    json={"query": query, "query_type": search_type},
                    headers=headers,
                )
                assert resp.status_code == 200, f"Screen API returned {resp.status_code} for {query!r}"
                got_data = resp.json()
                got_tier = got_data.get("overall_label", "CLEAR")
                got_id = str(got_data.get("top_source_id") or "")
                got_score = round(float(got_data.get("top_score") or 0.0), 4)
                got_reason = str(got_data.get("reason") or "")
                got_all_ids = got_data.get("all_hit_ids") or []

            exp_tier = exp.get("overall_tier", "CLEAR")
            exp_id = str(exp.get("top_source_id") or "")
            exp_score = round(float(exp.get("top_score") or 0.0), 4)
            exp_reason = str(exp.get("reason") or "")
            exp_all_ids = exp.get("all_hit_ids") or []

            diffs: Dict[str, Any] = {}
            if got_tier != exp_tier:
                tier_diffs += 1
                diffs["overall_tier"] = (exp_tier, got_tier)
            if got_id != exp_id:
                record_id_diffs += 1
                diffs["top_source_id"] = (exp_id, got_id)
            if abs(got_score - exp_score) >= 0.0001:
                score_diffs += 1
                diffs["top_score"] = (exp_score, got_score)
            if got_reason != exp_reason:
                reason_diffs += 1
                diffs["reason"] = (exp_reason, got_reason)
            if got_all_ids != exp_all_ids:
                diffs["all_hit_ids"] = (exp_all_ids, got_all_ids)

            if diffs:
                mismatches.append({"key": key, "query": query, "search_type": search_type, "diffs": diffs})

    elapsed = round(time.perf_counter() - t0, 2)
    print(f"Canary Fast-Check Parity: {total_queries} queries in {elapsed:.2f}s | mismatches={len(mismatches)}")
    for m in mismatches[:10]:
        print("  DIFF:", m)

    return {
        "total_queries_checked": total_queries,
        "tier_differences": tier_diffs,
        "record_id_differences": record_id_diffs,
        "score_differences": score_diffs,
        "reason_differences": reason_diffs,
        "status": "ZERO_DIFF" if not mismatches else "DIFFS_DETECTED",
        "mismatches": mismatches,
        "elapsed_s": elapsed,
    }


if __name__ == "__main__":
    summary = run_parity()
    if summary["mismatches"]:
        sys.exit(1)
