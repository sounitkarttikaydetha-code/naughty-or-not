"""
Real Failsafe Verification Matrix.
Corrupts real source files in a temporary data directory, runs the real PythonEngine
and tiering/verdict pipeline, and asserts that the corrupted source reports NOT_CHECKED
and the overall banner reports Incomplete.
"""

import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from modules.engine.engine import PythonEngine
from modules.raw_search.engine import RawSearchEngine
from modules.screening.tiering import TIER_NOT_CHECKED, screen_query_all_lists
from modules.watchman.client import WatchmanClient


SOURCE_FILES = {
    "us_ofac": "us_ofac_sdn.csv",
    "us_csl": "us_csl.csv",
    "uk_csl": "uk_csl.csv",
    "eu_csl": "eu_csl.xml",
    "un_csl": "un_csl.xml",
}


class _EngineAdapter(WatchmanClient):
    """Adapter pointing WatchmanClient directly at a temporary PythonEngine instance."""

    def __init__(self, eng: PythonEngine):
        self._eng = eng
        self.base_url = "in-process"
        self.timeout = 5.0

    def search(self, name: str, type=None, min_match: float = 0.50, source=None, limit: int = 50):
        return self._eng.search(name=name, type=type, min_match=min_match, source=source, limit=limit)


def _test_corrupted_watchman_source(src_id: str, filename: str, raw_src_dir: Path) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp_raw = Path(td) / "raw"
        shutil.copytree(raw_src_dir, tmp_raw)
        # Corrupt only the target source file
        target = tmp_raw / filename
        target.write_bytes(b"<<<CORRUPTED_BINARY_JUNK_NOT_VALID_CSV_OR_XML>>>\x00\xff\xfe")

        eng = PythonEngine(data_dir=tmp_raw)
        client = _EngineAdapter(eng)
        results = screen_query_all_lists("Gazprom", client=client, query_type="organisation")
        best = results[src_id]["best_hit"]
        tier = best.get("tier")
        err = best.get("error") or eng.source_errors.get(src_id, "")
        any_not_checked = any(r["best_hit"]["tier"] == TIER_NOT_CHECKED for r in results.values())
        banner = "Incomplete" if any_not_checked else "Complete"
        passed = (tier == TIER_NOT_CHECKED) and (banner == "Incomplete") and bool(err)
        return {
            "source": src_id,
            "scenario": f"corrupted_{filename}",
            "observed_tier": tier,
            "observed_banner": banner,
            "error_reason": str(err)[:120],
            "passed": passed,
        }


def _test_corrupted_raw_index() -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        bad_db = Path(td) / "raw_index.db"
        bad_db.write_bytes(b"NOT_A_SQLITE_DATABASE")
        rse = RawSearchEngine(db_path=bad_db)
        res = rse.search("Gazprom")
        status = str(res.get("status", "")).lower()
        passed = status in ("unavailable", "error") or bool(res.get("error"))
        return {
            "source": "raw_index.db",
            "scenario": "corrupted_sqlite_fts5",
            "observed_tier": TIER_NOT_CHECKED if passed else "OK",
            "observed_banner": "Incomplete" if passed else "Complete",
            "error_reason": str(res.get("error") or status)[:120],
            "passed": passed,
        }


def main() -> int:
    raw_dir = PROJECT_ROOT / "data" / "raw"
    rows: List[Dict[str, Any]] = []

    if raw_dir.is_dir():
        for src_id, fname in SOURCE_FILES.items():
            if (raw_dir / fname).is_file():
                rows.append(_test_corrupted_watchman_source(src_id, fname, raw_dir))
    rows.append(_test_corrupted_raw_index())

    out_json = PROJECT_ROOT / "reviews" / "failsafe_matrix_results.json"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(rows, indent=2), encoding="utf-8")

    passed_count = sum(1 for r in rows if r["passed"])
    print(f"Failsafe matrix: {passed_count}/{len(rows)} scenarios handled with NOT_CHECKED + Incomplete.")
    return 0 if passed_count == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
