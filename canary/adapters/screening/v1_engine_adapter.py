"""Adapter wrapping the v1.2.12 screening, country, text search, source, and reporting modules."""
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


class V1EngineAdapter:
    """Delegates screening and reporting to the proven v1.2.12 engine for 100% parity."""

    def __init__(self) -> None:
        self._python_engine_inst = None
        self._india_client_inst = None
        self._aviation_client_inst = None
        self._country_engine_inst = None
        self._raw_search_inst = None
        self._source_manager_inst = None

    @property
    def _python_engine(self):
        if self._python_engine_inst is None:
            from modules.engine.engine import PythonEngine
            self._python_engine_inst = PythonEngine()
        return self._python_engine_inst

    @property
    def _india_client(self):
        if self._india_client_inst is None:
            from modules.india.client import IndiaClient
            self._india_client_inst = IndiaClient()
        return self._india_client_inst

    @property
    def _aviation_client(self):
        if self._aviation_client_inst is None:
            from modules.aviation.client import AviationClient
            self._aviation_client_inst = AviationClient()
        return self._aviation_client_inst

    @property
    def _country_engine(self):
        if self._country_engine_inst is None:
            from modules.screening.country import CountryEngine
            self._country_engine_inst = CountryEngine()
        return self._country_engine_inst

    @property
    def _raw_search(self):
        if self._raw_search_inst is None:
            from modules.raw_search.engine import RawSearchEngine
            self._raw_search_inst = RawSearchEngine()
        return self._raw_search_inst

    @property
    def _source_manager(self):
        if self._source_manager_inst is None:
            from modules.common.source_manager import SourceManager
            self._source_manager_inst = SourceManager()
        return self._source_manager_inst

    def reload_index(self) -> None:
        """Reset cached engine instances so workers pick up newly refreshed lists/indexes."""
        self._python_engine_inst = None
        self._india_client_inst = None
        self._aviation_client_inst = None
        self._country_engine_inst = None
        self._raw_search_inst = None
        self._source_manager_inst = None

    def get_list_dates(self) -> Dict[str, str]:
        """Return publication date per configured source."""
        dates: Dict[str, str] = {}
        for src_id in self._source_manager.registry:
            st = self._source_manager.get_source_state(src_id)
            dates[src_id] = str(st.get("publication_date") or "")
        return dates

    def screen_entity(
        self,
        query: str,
        query_type: str = "organisation",
        identifiers: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        from modules.screening.identifiers import validate_and_normalize_imo
        from modules.screening.tiering import (
            TIER_BELOW_THRESHOLD,
            TIER_NO_MATCH,
            TIER_POSSIBLE_MATCH,
            TIER_POTENTIAL_MATCH,
            screen_query_all_lists,
            tier_india_results,
        )
        from scripts.run_query_set import _merge_india_results, _normalize_query_type, _summarize_list_results

        t0 = time.perf_counter()
        st_low = (query_type or "").strip().lower()
        q_type = _normalize_query_type(query_type)

        # Extract IMO numbers from query if none explicitly supplied
        id_vals: List[str] = []
        imo_warnings: List[str] = []
        raw_ids = list(identifiers or [])
        if not raw_ids:
            raw_ids = re.findall(r"\bIMO\s*\d{5,9}\b", query, flags=re.IGNORECASE)
        for val in raw_ids:
            if "imo" in str(val).lower() or (st_low == "vessel" and str(val).strip().isdigit()):
                ok, norm, err = validate_and_normalize_imo(str(val))
                if ok and norm:
                    id_vals.append(f"IMO {norm}")
                elif err:
                    imo_warnings.append(err)
            else:
                id_vals.append(str(val).strip())

        raw_lists = screen_query_all_lists(
            query,
            client=self._python_engine,
            query_type="Aircraft" if st_low == "aircraft" else q_type,
            enable_transliteration=True,
            identifiers=id_vals or None,
        )

        if st_low != "aircraft":
            in_type = "INDIVIDUAL" if q_type and q_type.lower() == "person" else ("ALL" if q_type is None else "ORGANIZATION")
            ir = self._india_client.screen(query, search_type=in_type)
            _merge_india_results(raw_lists, ir, query=query, query_type=q_type, identifiers=id_vals or None)

        overall_label, top_src, top_id, top_name, top_score, red_cnt, orange_cnt, info_cnt, all_ids = _summarize_list_results(raw_lists)

        aviation_detail: Optional[Dict[str, Any]] = None
        if st_low == "aircraft":
            ares = self._aviation_client.check_aircraft(registration=query)
            aviation_detail = ares
            av_tier = str(ares.get("tier") or "CLEAR").upper()
            if av_tier not in {"CLEAR", "UNKNOWN", ""} and overall_label == "CLEAR":
                overall_label = av_tier
                top_src = "aviation_bis"

        elapsed_ms = int((time.perf_counter() - t0) * 1000)

        tier_rank = {
            TIER_POTENTIAL_MATCH: 3,
            "LIKELY": 3,
            TIER_POSSIBLE_MATCH: 2,
            "POSSIBLE": 2,
            TIER_BELOW_THRESHOLD: 1,
            "INFO": 1,
            TIER_NO_MATCH: 0,
        }
        overall_tier = TIER_NO_MATCH
        max_score = 0.0
        top_reason = "none"
        lists_out: Dict[str, Dict[str, Any]] = {}
        for src_id, v in raw_lists.items():
            best = v.get("best_hit") if isinstance(v, dict) else None
            if isinstance(best, dict):
                t = best.get("tier") or TIER_NO_MATCH
                sc = float(best.get("score") or 0.0)
                hit_out = {
                    "tier": t,
                    "score": round(sc, 4),
                    "reason": best.get("reason") or "none",
                    "primary_name": best.get("primary_name") or "—",
                    "matched_name": best.get("matched_name") or "—",
                    "source_id": str(best.get("source_id") or "—"),
                }
            else:
                t = TIER_NO_MATCH
                sc = 0.0
                hit_out = {
                    "tier": TIER_NO_MATCH,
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
            if src_id == top_src:
                top_reason = hit_out["reason"]

        return {
            "query": query,
            "query_type": query_type,
            "lists": lists_out,
            "overall_tier": overall_tier,
            "overall_label": overall_label,
            "top_source": top_src,
            "top_source_id": str(top_id),
            "top_name": top_name,
            "top_score": round(float(top_score), 4),
            "max_score": round(float(max_score), 4),
            "reason": top_reason,
            "all_hit_ids": all_ids,
            "red_count": red_cnt,
            "orange_count": orange_cnt,
            "info_count": info_cnt,
            "aviation": aviation_detail,
            "warnings": imo_warnings,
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
            "overall_tier": str(res.get("overall_tier") or "CLEAR").upper(),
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

    def text_search(
        self,
        query: str,
        source: Optional[str] = None,
        search_field: str = "All fields",
        limit: int = 50,
    ) -> Dict[str, Any]:
        sources = [source] if source and source.lower() != "all" else None
        return self._raw_search.search(query, sources=sources, search_field=search_field, limit=limit)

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
