"""Automated Fast-Check Results Parity Tests for Canary v2 vs stable v1.2.12."""
from scripts.dev.run_results_parity import run_parity


def test_fast_check_parity_matches_stable_v1212():
    """Run golden set, 19 agreed, 29 independent, and 50 sampled queries through Canary API."""
    summary = run_parity()
    assert summary["total_queries_checked"] == 80
    assert summary["tier_differences"] == 0, f"Tier diffs: {summary['mismatches'][:3]}"
    assert summary["record_id_differences"] == 0, f"ID diffs: {summary['mismatches'][:3]}"
    assert summary["score_differences"] == 0, f"Score diffs: {summary['mismatches'][:3]}"
    assert summary["status"] == "ZERO_DIFF", f"Mismatches: {summary['mismatches'][:3]}"
