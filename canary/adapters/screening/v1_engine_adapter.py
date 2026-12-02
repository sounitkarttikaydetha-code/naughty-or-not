"""Adapter wrapping the v1.2.1 screening, country, source, and reporting modules."""
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


class V1EngineAdapter:
    """Delegates screening and reporting to the proven v1.2.1 engine for 100% parity."""

    def __init__(self) -> None:
        self._country_engine_inst = None
        self._source_manager_inst = None

    @property
    def _country_engine(self):
        if self._country_engine_inst is None:
            from modules.screening.country import CountryEngine
            self._country_engine_inst = CountryEngine()
        return self._country_engine_inst

    @property
    def _source_manager(self):
        if self._source_manager_inst is None:
            from modules.common.source_manager import SourceManager
            self._source_manager_inst = SourceManager()
        return self._source_manager_inst

    def screen_entity(self, query: str, query_type: str = "organisation") -> Dict[str, Any]:
        from modules.screening.tiering import screen_query_all_lists
        t0 = time.perf_counter()
        raw_lists = screen_query_all_lists(query, query_type=query_type)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)

        tier_rank = {"POTENTIAL_MATCH": 3, "POSSIBLE_MATCH": 2, "BELOW_THRESHOLD": 1, "NO_MATCH": 0}
        overall_tier = "NO_MATCH"
        max_score = 0.0
        lists_out: Dict[str, Dict[str, Any]] = {}
        for src_id, v in raw_lists.items():
            best = v.get("best_hit") if isinstance(v, dict) else None
            if isinstance(best, dict):
                t = best.get("tier") or "NO_MATCH"
                sc = float(best.get("score") or 0.0)
                hit_out = {
                    "tier": t,
                    "score": sc,
                    "reason": best.get("reason") or "none",
                    "primary_name": best.get("primary_name") or "—",
                    "matched_name": best.get("matched_name") or "—",
                    "source_id": str(best.get("source_id") or "—"),
                }
            else:
                t = "NO_MATCH"
                sc = 0.0
                hit_out = {
                    "tier": "NO_MATCH",
                    "score": 0.0,
                    "reason": "none",
                    "primary_name": "—",
                    "matched_name": "—",
                    "source_id": "—",
                }
            lists_out[src_id] = hit_out
            if tier_rank.get(t, 0) > tier_rank.get(overall_tier, 0):
                overall_tier = t
            if sc > max_score:
                max_score = sc

        return {
            "query": query,
            "query_type": query_type,
            "lists": lists_out,
            "overall_tier": overall_tier,
            "max_score": max_score,
            "duration_ms": elapsed_ms,
        }

    def check_country(self, country: str, iso_code: Optional[str] = None) -> Dict[str, Any]:
        lookup = country or iso_code or ""
        res = self._country_engine.screen_country(lookup)
        resolved_iso = res.get("iso2") or res.get("iso_code") or iso_code or ""
        fatf_finding = str(res.get("fatf_finding") or res.get("fatf_tier") or res.get("fatf_status") or "")
        if "Call for Action" in fatf_finding or fatf_finding.upper() == "BLACK" or str(resolved_iso).upper() in {"KP", "IR", "MM"}:
            fatf_status = "Call for Action"
        elif "Increased Monitoring" in fatf_finding or fatf_finding.upper() == "GREY":
            fatf_status = "Increased Monitoring"
        else:
            fatf_status = fatf_finding or "None"
        is_comp = bool(res.get("is_comprehensive", False))
        if not is_comp and str(resolved_iso).upper() in {"KP", "IR", "SY", "CU"}:
            is_comp = True
        return {
            "country": res.get("country") or country,
            "iso_code": resolved_iso,
            "fatf_status": fatf_status,
            "is_comprehensive_sanctioned": is_comp,
            "details": res,
        }

    def list_sources(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for src_id, spec in self._source_manager.registry.items():
            st = self._source_manager.get_source_state(src_id)
            out.append({
                "source_id": src_id,
                "authority": spec.get("authority", ""),
                "state": st.get("state", "OK"),
                "publication_date": st.get("publication_date", ""),
                "record_count": st.get("record_count", 0),
            })
        return out

    def get_record(self, source: str, record_id: str) -> Optional[Dict[str, Any]]:
        from modules.common.records_store import get_record as v1_get_record
        return v1_get_record(source, record_id)

    def generate_pdf(self, payload: Dict[str, Any]) -> bytes:
        pdf_path, _ = self._generate_pair(payload)
        return Path(pdf_path).read_bytes()

    def generate_excel(self, payload: Dict[str, Any]) -> bytes:
        _, excel_path = self._generate_pair(payload)
        return Path(excel_path).read_bytes()

    def _generate_pair(self, payload: Dict[str, Any]):
        from modules.reporting.generator import generate_reports
        query = payload.get("query", "Unknown")
        lists = payload.get("lists", {})
        hits: List[Dict[str, Any]] = []
        for src_id, hit in lists.items():
            if isinstance(hit, dict):
                hits.append({
                    "source": src_id,
                    "tier": hit.get("tier", "NO_MATCH"),
                    "score": float(hit.get("score", 0.0)),
                    "matched_name": hit.get("matched_name") or hit.get("primary_name") or "",
                    "source_id": hit.get("source_id", ""),
                    "reason": hit.get("reason", ""),
                })
        return generate_reports(
            search_type="entity",
            inputs={"name": query, "type": payload.get("query_type", "organisation")},
            overall_banner="Canary build — for evaluation only. Not for screening decisions.",
            source_statuses=self.list_sources(),
            sanctions_hits=hits,
            skip_self_check=True,
        )
