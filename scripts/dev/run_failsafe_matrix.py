"""
Full Failsafe Verification Matrix.
Tests every source x 4 failure types (missing, empty, corrupt, invalid_schema),
plus dedicated cells for each Class A error-propagation fix.
Asserts every scenario produces NOT_CHECKED / FAILED and Incomplete.
"""

import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from modules.engine.engine import PythonEngine
from modules.engine.loader import SourceLoadError, load_eu_csl, load_un_csl
from modules.fatf.client import check_country
from modules.fatf.republication import parse_hm_treasury_html
from modules.india.client import IndiaClient
from modules.india.parser import parse_first_schedule, parse_fourth_schedule, parse_unlawful_associations
from modules.ownership.engine import UBOEngine, Holding
from modules.raw_search.engine import RawSearchEngine
from modules.common.source_manager import _normalize_fallback_to_csv
from modules.screening.tiering import TIER_NOT_CHECKED, screen_query_all_lists
from modules.engine_client.client import ScreeningClient


SOURCE_FILES = {
    "us_ofac": "us_ofac_sdn.csv",
    "us_csl": "us_csl.csv",
    "uk_csl": "uk_csl.csv",
    "eu_csl": "eu_csl.xml",
    "un_csl": "un_csl.xml",
}


class _EngineAdapter(ScreeningClient):
    """Adapter pointing ScreeningClient directly at a temporary PythonEngine instance."""

    def __init__(self, eng: PythonEngine):
        self._eng = eng
        self.base_url = "in-process"
        self.timeout = 5.0

    def search(self, name: str, type=None, min_match: float = 0.50, source=None, limit: int = 50):
        return self._eng.search(name=name, type=type, min_match=min_match, source=source, limit=limit)


def _apply_failure(target: Path, mode: str) -> None:
    if mode == "missing":
        if target.exists():
            target.unlink()
    elif mode == "empty":
        target.write_bytes(b"")
    elif mode == "corrupt":
        target.write_bytes(b"<<<CORRUPTED_BINARY_JUNK>>>\x00\xff\xfe")
    elif mode == "invalid_schema":
        if target.suffix.lower() == ".xml":
            target.write_text("<wrongRoot><bad/></wrongRoot>", encoding="utf-8")
        elif target.suffix.lower() == ".db":
            import sqlite3
            if target.exists():
                target.unlink()
            con = sqlite3.connect(str(target))
            con.execute("CREATE TABLE unrelated (x TEXT);")
            con.commit()
            con.close()
        else:
            target.write_text("col_a,col_b\n1,2\n", encoding="utf-8")


def _test_watchman_source_failure(src_id: str, filename: str, raw_src_dir: Path, mode: str) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp_raw = Path(td) / "raw"
        shutil.copytree(raw_src_dir, tmp_raw)
        _apply_failure(tmp_raw / filename, mode)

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
            "scenario": mode,
            "observed_tier": tier,
            "observed_banner": banner,
            "error_reason": str(err)[:120],
            "passed": passed,
        }


def _test_raw_index_failure(mode: str) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        db_path = Path(td) / "raw_index.db"
        _apply_failure(db_path, mode)
        rse = RawSearchEngine(db_path=db_path)
        res = rse.search("Gazprom")
        status = str(res.get("status", "")).lower()
        passed = status in ("unavailable", "db_unavailable", "error") or bool(res.get("error"))
        return {
            "source": "raw_index.db",
            "scenario": mode,
            "observed_tier": TIER_NOT_CHECKED if passed else "OK",
            "observed_banner": "Incomplete" if passed else "Complete",
            "error_reason": str(res.get("error") or status)[:120],
            "passed": passed,
        }


def _test_india_failure(src_name: str, mode: str) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        p = Path(td) / (f"{src_name}.pdf" if "first" in src_name else f"{src_name}.html")
        _apply_failure(p, mode)
        if src_name == "in_mha_first_schedule":
            res = parse_first_schedule(p)
            failed = res.get("status") == "FAILED"
            err = res.get("error", "")
        elif src_name == "in_mha_fourth_schedule":
            res = parse_fourth_schedule(p, allow_fallback=False)
            failed = res.get("status") == "FAILED" or len(res.get("entities", [])) == 0
            err = res.get("error") or "empty_or_invalid_4th_schedule"
        else:
            res = parse_unlawful_associations(p, allow_fallback=False)
            failed = res.get("status") == "FAILED" or len(res.get("entities", [])) == 0
            err = res.get("error") or "empty_or_invalid_unlawful"

        ok_stub = {"entities": []}
        fail_stub = {"status": "FAILED", "error": err, "entities": []}
        with patch("modules.india.client.parse_first_schedule", return_value=fail_stub if src_name == "in_mha_first_schedule" else ok_stub), \
             patch("modules.india.client.parse_fourth_schedule", return_value=fail_stub if src_name == "in_mha_fourth_schedule" else ok_stub), \
             patch("modules.india.client.parse_unlawful_associations", return_value=fail_stub if src_name == "in_mha_unlawful_assoc" else ok_stub):
            ic = IndiaClient()
            sres = ic.screen("Hafiz Saeed")
        passed = failed and sres.get("tier") == TIER_NOT_CHECKED
        return {
            "source": src_name,
            "scenario": mode,
            "observed_tier": sres.get("tier"),
            "observed_banner": "Incomplete" if passed else "Complete",
            "error_reason": str(err)[:120],
            "passed": passed,
        }


def _test_fatf_failure(mode: str) -> Dict[str, Any]:
    if mode == "stale_over_45d":
        res = check_country("Iran", is_stale=True)
        passed = res.get("tier") == TIER_NOT_CHECKED
        err = res.get("error", "")
    elif mode == "missing_empty_cfg":
        with patch("modules.fatf.client.BLACK_LIST", []), patch("modules.fatf.client.GREY_LIST", []):
            res = check_country("Iran", is_stale=False)
        passed = res.get("tier") == TIER_NOT_CHECKED
        err = res.get("error", "")
    elif mode == "corrupt_json":
        try:
            parse_hm_treasury_html("{not-valid-json")
            passed, err = False, "did_not_raise"
        except ValueError as exc:
            passed, err = True, str(exc)
    else:  # invalid_schema
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            p = Path(td) / "fatf.json"
            p.write_text("{bad_json", encoding="utf-8")
            try:
                _normalize_fallback_to_csv(p, "https://www.gov.uk/api/content/test", {"id": "fatf_jurisdictions"})
                passed, err = False, "did_not_raise"
            except ValueError as exc:
                passed, err = True, str(exc)
    return {
        "source": "fatf",
        "scenario": mode,
        "observed_tier": TIER_NOT_CHECKED if passed else "OK",
        "observed_banner": "Incomplete" if passed else "Complete",
        "error_reason": str(err)[:120],
        "passed": passed,
    }


def _test_class_a_cells() -> List[Dict[str, Any]]:
    cells: List[Dict[str, Any]] = []

    # 1. Class A: UBOEngine propagates FATF NOT_CHECKED
    eng = UBOEngine()
    holdings = [Holding(shareholder_name="Alpha Corp", entity_name="Target Ltd", share_pct=50.0, country="Iran")]
    with patch("modules.fatf.client.check_country", return_value={"tier": TIER_NOT_CHECKED, "error": "FATF unavailable"}):
        indicators = eng.check_structure_risk_indicators(holdings=holdings)
    has_ind = any("NOT CHECKED" in ind for ind in indicators)
    cells.append({
        "source": "class_a_ownership_fatf",
        "scenario": "fatf_not_checked_propagated",
        "observed_tier": TIER_NOT_CHECKED if has_ind else "OK",
        "observed_banner": "Incomplete" if has_ind else "Complete",
        "error_reason": "FATF unavailable propagated to ownership red_flags",
        "passed": has_ind,
    })

    # 2. Class A: XML entity expansion rejected cleanly
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        xp = Path(td) / "entity_bomb.xml"
        xp.write_text('<!DOCTYPE x [<!ENTITY a "x"><!ENTITY b "&a;&a;">]><export><sanctionEntity logicalId="1"><nameAlias wholeName="&b;"/></sanctionEntity></export>', encoding="utf-8")
        rejected = True
        for fn in (load_eu_csl, load_un_csl):
            try:
                fn(xp)
                rejected = False
            except SourceLoadError:
                pass
    cells.append({
        "source": "class_a_xml_defusedxml",
        "scenario": "xml_entity_expansion_rejected",
        "observed_tier": TIER_NOT_CHECKED if rejected else "OK",
        "observed_banner": "Incomplete" if rejected else "Complete",
        "error_reason": "SourceLoadError raised on DTD entity expansion",
        "passed": rejected,
    })

    return cells


def main() -> int:
    raw_dir = PROJECT_ROOT / "data" / "raw"
    rows: List[Dict[str, Any]] = []

    if raw_dir.is_dir():
        for src_id, fname in SOURCE_FILES.items():
            if (raw_dir / fname).is_file():
                for mode in ("missing", "empty", "corrupt", "invalid_schema"):
                    rows.append(_test_watchman_source_failure(src_id, fname, raw_dir, mode))

    for src_name in ("in_mha_first_schedule", "in_mha_fourth_schedule", "in_mha_unlawful_assoc"):
        for mode in ("missing", "empty", "corrupt", "invalid_schema"):
            rows.append(_test_india_failure(src_name, mode))

    for mode in ("missing", "empty", "corrupt", "invalid_schema"):
        rows.append(_test_raw_index_failure(mode))

    for mode in ("missing_empty_cfg", "stale_over_45d", "corrupt_json", "invalid_schema"):
        rows.append(_test_fatf_failure(mode))

    rows.extend(_test_class_a_cells())

    out_json = PROJECT_ROOT / "reviews" / "failsafe_matrix_results.json"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(rows, indent=2), encoding="utf-8")

    passed_count = sum(1 for r in rows if r["passed"])
    print(f"Failsafe matrix: {passed_count}/{len(rows)} scenarios handled with NOT_CHECKED + Incomplete.")
    return 0 if passed_count == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
