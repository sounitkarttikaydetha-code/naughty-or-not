"""Adapter wrapping the v1.2.12 screening, country, text search, ownership, source, and reporting modules."""
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class V1EngineAdapter:
    """Delegates screening and reporting to the proven v1.2.12 engine for 100% parity."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._active_generation: Optional[str] = None
        self._screening_client_inst = None
        self._india_client_inst = None
        self._aviation_client_inst = None
        self._country_engine_inst = None
        self._fatf_client_inst = None
        self._raw_search_inst = None
        self._source_manager_inst = None
        self._ownership_engine_inst = None
        self._sync_generation()

    @property
    def current_generation(self) -> str:
        return self._active_generation or "default"

    def _sync_generation(self) -> bool:
        """Check CANARY_SHARED_INDEX_DIR/active_generation.json; reload engine atomically if swapped."""
        shared_dir = os.environ.get("CANARY_SHARED_INDEX_DIR", "").strip()
        if not shared_dir:
            return False
        pointer = Path(shared_dir) / "active_generation.json"
        if not pointer.is_file():
            return False
        try:
            data = json.loads(pointer.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        gen_id = str(data.get("generation") or "")
        if not gen_id or gen_id == self._active_generation:
            return False
        with self._lock:
            if gen_id == self._active_generation:
                return False
            if data.get("cache_dir"):
                os.environ["NAUGHTY_CACHE_DIR"] = str(data["cache_dir"])
            if data.get("raw_index_db") and Path(str(data["raw_index_db"])).is_file():
                os.environ["NAUGHTY_INDEX_DB_PATH"] = str(data["raw_index_db"])
            if data.get("index_dir"):
                os.environ["CANARY_INDEX_DIR"] = str(data["index_dir"])
            self.reload_index()
            self._active_generation = gen_id
            return True

    @property
    def _screening_client(self):
        if self._screening_client_inst is None:
            from modules.engine_client.client import ScreeningClient
            self._screening_client_inst = ScreeningClient()
        return self._screening_client_inst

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
    def _fatf_client(self):
        if self._fatf_client_inst is None:
            from modules.fatf.client import FATFClient
            self._fatf_client_inst = FATFClient()
        return self._fatf_client_inst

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

    @property
    def _ownership_engine(self):
        if self._ownership_engine_inst is None:
            from modules.ownership.engine import OwnershipEngine
            self._ownership_engine_inst = OwnershipEngine()
        return self._ownership_engine_inst

    def reload_index(self) -> None:
        """Reset cached engine instances so workers pick up newly refreshed lists/indexes."""
        try:
            from modules.engine_client.client import reset_python_engine
            reset_python_engine()
        except Exception:
            pass
        self._screening_client_inst = None
        self._india_client_inst = None
        self._aviation_client_inst = None
        self._country_engine_inst = None
        self._fatf_client_inst = None
        self._raw_search_inst = None
        self._source_manager_inst = None
        self._ownership_engine_inst = None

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
        **kwargs: Any,
    ) -> Dict[str, Any]:
        from modules.screening.config import PHONETIC_ENABLED
        from modules.screening.identifiers import IMO_LOG_NOTE, validate_and_normalize_imo
        from modules.screening.tiering import (
            TIER_BELOW_THRESHOLD,
            TIER_NO_MATCH,
            TIER_NOT_CHECKED,
            TIER_POSSIBLE_MATCH,
            TIER_POTENTIAL_MATCH,
            screen_query_all_lists,
            tier_india_results,
        )
        from scripts.run_query_set import _merge_india_results, _normalize_query_type, _summarize_list_results

        self._sync_generation()
        t0 = time.perf_counter()
        st_low = (query_type or "").strip().lower()
        q_type = _normalize_query_type(query_type)

        dob = kwargs.get("dob") or None
        nationality = kwargs.get("nationality") or None
        country = kwargs.get("country") or ""
        aoc = kwargs.get("aoc") or ""
        icao = kwargs.get("icao") or ""
        msn = kwargs.get("msn") or ""
        operator = kwargs.get("operator") or ""
        imo = kwargs.get("imo") or ""
        imo_note = kwargs.get("imo_note") or ""
        use_india = bool(kwargs.get("use_india", True))
        use_aviation = bool(kwargs.get("use_aviation", True))
        use_country_risk = bool(kwargs.get("use_country_risk", True))
        generate_report = bool(kwargs.get("generate_report", False))
        manual_checks = list(kwargs.get("manual_checks") or [])

        # Extract & validate identifiers (normalizing valid IMO to 7 digits)
        id_vals: List[str] = []
        imo_warnings: List[str] = []
        raw_ids = list(identifiers or [])
        if imo:
            raw_ids.append(imo)
        if not raw_ids:
            raw_ids = re.findall(r"\bIMO\s*\d{5,9}\b", query, flags=re.IGNORECASE)
        for val in raw_ids:
            s_val = str(val).strip()
            if not s_val:
                continue
            if "imo" in s_val.lower() or (st_low == "vessel" and s_val.isdigit()):
                ok, norm, err = validate_and_normalize_imo(s_val)
                if ok and norm:
                    id_vals.append(norm)
                elif err:
                    imo_warnings.append(err)
            else:
                id_vals.append(s_val)

        raw_lists = screen_query_all_lists(
            query,
            client=self._screening_client,
            query_type="Aircraft" if st_low == "aircraft" else q_type,
            dob=dob,
            nationality=nationality,
            enable_transliteration=True,
            identifiers=id_vals or None,
        )

        # Preserve pre-merge India response when UI needs full source statuses
        in_res = None
        if st_low != "aircraft" and use_india:
            in_type = "INDIVIDUAL" if q_type and q_type.lower() == "person" else ("ALL" if q_type is None else "ORGANIZATION")
            in_res = self._india_client.screen(query, search_type=in_type)
            _merge_india_results(raw_lists, in_res, query=query, query_type=q_type, identifiers=id_vals or None)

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
        is_incomplete = False
        sanctions_hits: List[Dict[str, Any]] = []
        source_statuses: List[Dict[str, Any]] = []
        per_list_data: Dict[str, Any] = {}
        lists_out: Dict[str, Dict[str, Any]] = {}
        all_screening_candidates: List[Dict[str, Any]] = []

        core_sources = ["us_ofac", "us_csl", "uk_csl", "eu_csl", "un_csl"]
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

            if src_id in core_sources and isinstance(v, dict):
                per_list_data[src_id] = v
                below_count = v.get("below_threshold_count", 0)
                src_meta = self._source_manager.registry.get(src_id, {})
                src_state = self._source_manager.get_source_state(src_id)
                if t == TIER_NOT_CHECKED:
                    is_incomplete = True
                source_statuses.append({
                    "id": src_id,
                    "authority": src_meta.get("authority", src_id.upper()),
                    "date": src_state.get("publication_date") or "current",
                    "status": "FAILED" if t == TIER_NOT_CHECKED else "OK",
                    "tier": t,
                    "below_count": below_count,
                })
                if t == TIER_POTENTIAL_MATCH:
                    sanctions_hits.append(best)
                    for rh in v.get("red_hits", [])[1:]:
                        sanctions_hits.append(rh)
                elif t == TIER_POSSIBLE_MATCH:
                    sanctions_hits.append(best)

                best_id_str = str((best or {}).get("source_id") or "")
                for c in v.get("all_candidates", []):
                    cand_copy = dict(c)
                    cand_copy["is_top_hit"] = 1 if (cand_copy.get("source_id") and str(cand_copy.get("source_id")) == best_id_str) else 0
                    all_screening_candidates.append(cand_copy)

        aviation_hits: List[Dict[str, Any]] = []
        country_risk_hits: List[Dict[str, Any]] = []
        pdf_path_str: Optional[str] = None
        excel_path_str: Optional[str] = None
        pdf_error: Optional[Dict[str, Any]] = None
        banner_text = ""
        banner_type = "success"
        is_non_latin = any(
            raw_lists.get(s, {}).get("is_non_latin") for s in core_sources if isinstance(raw_lists.get(s), dict)
        )
        non_latin_warning = (
            "This name contains non-Latin characters. Automatic matching is limited — also use Text search and Manual check."
            if is_non_latin
            else None
        )
        searched_as_text = next(
            (
                raw_lists.get(s, {}).get("searched_as")
                for s in core_sources
                if isinstance(raw_lists.get(s), dict) and raw_lists.get(s, {}).get("searched_as")
            ),
            None,
        )

        # Extended UI mode: India status card, Aviation screening, Country risk, Report generation, legacy audit log
        if generate_report or kwargs.get("full_ui_details"):
            if use_india and in_res is not None:
                tiered_in = tier_india_results(
                    query=query,
                    india_res=in_res,
                    query_type=q_type,
                    dob=dob,
                    nationality=nationality,
                    identifiers=id_vals or None,
                )
                in_tier = tiered_in.get("tier", TIER_NO_MATCH)
                in_status = (
                    "FAILED"
                    if (
                        in_tier == TIER_NOT_CHECKED
                        or in_res.get("status") == "FAILED"
                        or in_res.get("finding") == "SOURCE_UNAVAILABLE"
                    )
                    else "OK"
                )
                if in_status == "FAILED":
                    is_incomplete = True
                source_statuses.append({
                    "id": "in_mha",
                    "authority": "MHA (India UAPA)",
                    "date": in_res.get("last_good_date") or "Not stated by publisher",
                    "status": in_status,
                    "tier": in_tier,
                    "below_count": len(tiered_in.get("info_hits", [])),
                })
                if in_tier == TIER_POTENTIAL_MATCH:
                    overall_tier = TIER_POTENTIAL_MATCH
                    sanctions_hits.extend(tiered_in.get("red_hits", []))
                elif in_tier == TIER_POSSIBLE_MATCH:
                    if overall_tier != TIER_POTENTIAL_MATCH:
                        overall_tier = TIER_POSSIBLE_MATCH
                    sanctions_hits.extend(tiered_in.get("orange_hits", []))
                for m in in_res.get("matches", []):
                    all_screening_candidates.append({
                        "source_list": "in_mha",
                        "tier": in_tier,
                        "primary_name": m.get("listed_name"),
                        "matched_name": m.get("matched_name"),
                        "source_id": m.get("id"),
                        "score": float(m.get("score") or 0.0),
                        "reason": "mha_core_match" if in_tier == TIER_POTENTIAL_MATCH else "mha_partial",
                        "is_top_hit": 1,
                    })
            else:
                source_statuses.append({
                    "id": "in_mha",
                    "authority": "MHA (India UAPA)",
                    "date": "—",
                    "status": "NOT_RUN",
                    "tier": "NOT_RUN",
                    "below_count": 0,
                })

            if use_aviation and st_low in ("airline", "aircraft"):
                if st_low == "airline":
                    av_res = self._aviation_client.screen_airline(
                        name=query,
                        aoc_state=aoc or country or None,
                        icao=icao or None,
                    )
                    av_status = (
                        "FAILED"
                        if (
                            av_res.get("tier") == TIER_NOT_CHECKED
                            or av_res.get("finding") == "SOURCE_UNAVAILABLE"
                            or av_res.get("status") == "FAILED"
                        )
                        else "OK"
                    )
                    if av_status == "FAILED":
                        is_incomplete = True
                    source_statuses.append({
                        "id": "eu_air_safety",
                        "authority": "EU Air Safety (EC)",
                        "date": av_res.get("last_good_date", "current"),
                        "status": av_status,
                        "tier": av_res.get("tier", TIER_NO_MATCH),
                        "below_count": 0,
                    })
                    for hit in av_res.get("findings", []):
                        aviation_hits.append(hit)
                        if overall_tier != TIER_POTENTIAL_MATCH:
                            overall_tier = TIER_POSSIBLE_MATCH
                elif st_low == "aircraft":
                    av_res = self._aviation_client.screen_aircraft(
                        tail_number=query,
                        msn=msn or None,
                        operator=operator or None,
                    )
                    av_status = (
                        "FAILED"
                        if (
                            av_res.get("tier") == TIER_NOT_CHECKED
                            or av_res.get("finding") == "SOURCE_UNAVAILABLE"
                            or av_res.get("status") == "FAILED"
                        )
                        else "OK"
                    )
                    if av_status == "FAILED":
                        is_incomplete = True
                    source_statuses.append({
                        "id": "bis_aircraft",
                        "authority": "US BIS (Export Admin)",
                        "date": av_res.get("last_good_date", "current"),
                        "status": av_status,
                        "tier": av_res.get("tier", TIER_NO_MATCH),
                        "below_count": 0,
                    })
                    for hit in av_res.get("findings", []):
                        aviation_hits.append(hit)
                        if hit.get("result_type") == "EAR_RESTRICTION":
                            overall_tier = TIER_POTENTIAL_MATCH
                        elif overall_tier != TIER_POTENTIAL_MATCH:
                            overall_tier = TIER_POSSIBLE_MATCH

            country_to_check = nationality or country or aoc
            if use_country_risk and country_to_check:
                fatf_res = self._fatf_client.screen_country(country_to_check)
                fatf_status = (
                    "FAILED"
                    if (
                        fatf_res.get("tier") == TIER_NOT_CHECKED
                        or fatf_res.get("status") == "FAILED"
                        or fatf_res.get("finding") == "SOURCE_UNAVAILABLE"
                    )
                    else "OK"
                )
                if fatf_status == "FAILED":
                    is_incomplete = True
                source_statuses.append({
                    "id": "fatf",
                    "authority": "FATF High-Risk & Monitored",
                    "date": fatf_res.get("statement_date") or "Not stated by publisher",
                    "status": fatf_status,
                    "tier": fatf_res.get("tier", TIER_NO_MATCH),
                    "below_count": 0,
                })
                finding = fatf_res.get("finding")
                if finding in ("FATF_HIGH_RISK", "FATF_INCREASED_MONITORING"):
                    is_black = finding == "FATF_HIGH_RISK"
                    country_risk_hits.append({
                        "country": fatf_res.get("standardized_country") or country_to_check,
                        "list_type": "High-Risk (Black list)" if is_black else "Increased Monitoring (Grey list)",
                        "call_to_action": fatf_res.get("action", ""),
                        "risk_label": fatf_res.get("risk_label", "Country risk flag — not a sanctions finding"),
                    })
                    if overall_tier != TIER_POTENTIAL_MATCH:
                        overall_tier = TIER_POSSIBLE_MATCH
                try:
                    eu_hr = self._country_engine.check_eu_high_risk(country_to_check)
                    if eu_hr.get("eu_high_risk"):
                        country_risk_hits.append({
                            "country": country_to_check,
                            "list_type": "EU High-Risk Third Country (AML)",
                            "call_to_action": eu_hr["eu_high_risk_line"],
                            "risk_label": "Country risk flag (manually verified list) — separate from FATF",
                        })
                except Exception as exc:
                    logger.warning("EU high-risk check failed: %s", exc)

            if is_incomplete:
                banner_text = "INCOMPLETE — One or more sources were unavailable"
                banner_type = "info"
            elif overall_tier == TIER_POTENTIAL_MATCH:
                banner_text = "POTENTIAL MATCH — Match identified on official list"
                banner_type = "error"
            elif overall_tier == TIER_POSSIBLE_MATCH:
                banner_text = "POSSIBLE MATCH / RISK FLAG — Review and verification required"
                banner_type = "warning"
            elif is_non_latin:
                banner_text = "INFO — Non-Latin characters detected. Automatic matching is limited — also use Text search and Manual check."
                banner_type = "warning"
            else:
                banner_text = "NO MATCH — Clean on all checked sources"
                banner_type = "success"

            if generate_report:
                from modules.reporting.generator import ReportGenerationError, generate_reports
                from modules.reporting.logger import log_search

                search_type_title = query_type.capitalize()
                inputs_dict = {
                    "search_type": search_type_title,
                    "name": query,
                    "dob": dob or "",
                    "nationality": nationality or "",
                    "country": country or aoc or "",
                    "id_number": imo_note or (id_vals[0] if id_vals else ""),
                    "imo_status": imo_note or "",
                    "aircraft_type": kwargs.get("aircraft_type") or "",
                    "operator": operator or "",
                }
                try:
                    pdf_p, excel_p = generate_reports(
                        search_type=search_type_title,
                        inputs=inputs_dict,
                        overall_banner=banner_text,
                        source_statuses=source_statuses,
                        sanctions_hits=sanctions_hits,
                        aviation_hits=aviation_hits,
                        country_risk_hits=country_risk_hits,
                        all_candidates=all_screening_candidates,
                        manual_checks=manual_checks,
                        phonetic_enabled=PHONETIC_ENABLED,
                    )
                    pdf_path_str = str(pdf_p)
                    excel_path_str = str(excel_p)
                except ReportGenerationError as rge:
                    excel_path_str = str(rge.excel_path) if rge.excel_path else None
                    pdf_error = {"message": rge.message, "inputs": inputs_dict}
                    logger.error("PDF generation failed: %s", rge.message)

                report_file_name = (
                    Path(pdf_path_str).name
                    if pdf_path_str
                    else (Path(excel_path_str).name if excel_path_str else "FAILED")
                )
                log_search(
                    search_type=search_type_title,
                    inputs=inputs_dict,
                    source_results=source_statuses,
                    report_file_name=report_file_name,
                    query_type=q_type,
                    sources_checked=[s["id"] for s in source_statuses if s.get("status") != "NOT_RUN"],
                    duration_ms=elapsed_ms,
                    all_candidates=all_screening_candidates,
                    overall_tier=overall_tier,
                    phonetic_enabled=PHONETIC_ENABLED,
                )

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
            "banner_text": banner_text,
            "banner_type": banner_type,
            "is_incomplete": is_incomplete,
            "is_non_latin": is_non_latin,
            "non_latin_warning": non_latin_warning,
            "searched_as": searched_as_text,
            "sanctions_hits": sanctions_hits,
            "source_statuses": source_statuses,
            "per_list_data": per_list_data,
            "aviation_hits": aviation_hits,
            "country_risk_hits": country_risk_hits,
            "pdf_path": pdf_path_str,
            "excel_path": excel_path_str,
            "pdf_error": pdf_error,
            "phonetic_enabled": PHONETIC_ENABLED,
        }

    def check_country(self, country: str, iso_code: Optional[str] = None) -> Dict[str, Any]:
        from modules.screening.country import log_country_search

        lookup = country or iso_code or ""
        res = self._country_engine.screen_country(lookup)
        try:
            log_country_search(
                country_query=lookup,
                finding=res.get("overall_tier", "CLEAR"),
                banner_text=res.get("banner_text", ""),
                execution_time_ms=res.get("execution_time_ms", 0),
            )
        except Exception as exc:
            logger.debug("Legacy country log skipped: %s", exc)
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
            "iso2": res.get("iso2") or resolved_iso,
            "iso_code": resolved_iso,
            "flag": res.get("flag") or "",
            "fatf_status": fatf_status,
            "fatf_finding": res.get("fatf_finding") or fatf_status,
            "fatf_note": res.get("fatf_note") or "",
            "is_comprehensive_sanctioned": is_comp,
            "overall_tier": str(res.get("overall_tier") or "CLEAR").upper(),
            "banner_text": res.get("banner_text") or "",
            "regimes_data": res.get("regimes_data") or {},
            "eu_high_risk_line": res.get("eu_high_risk_line") or "",
            "eu_high_risk_stale": bool(res.get("eu_high_risk_stale", False)),
            "eu_banned_airlines_count": res.get("eu_banned_airlines_count", 0),
            "eu_banned_airlines": res.get("eu_banned_airlines") or [],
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
                "publication_date_source": st.get("publication_date_source", ""),
                "downloaded_at": st.get("downloaded_at", ""),
                "last_verified_at": st.get("last_verified_at", ""),
                "note": st.get("note", ""),
                "reference_only": bool(spec.get("reference_only") or spec.get("parser") == "reference_cross_check"),
                "verify_url": spec.get("verify_url") or spec.get("landing_page") or "",
                "record_url_template": spec.get("record_url_template") or "",
                "statement_date": st.get("statement_date", ""),
                "notice_date": st.get("notice_date", ""),
                "cross_check_status": st.get("cross_check_status", ""),
                "cross_check_note": st.get("cross_check_note", ""),
                "record_count": st.get("record_count", 0),
            })
        return out

    def get_sources_overview(self) -> Dict[str, Any]:
        from modules.common.list_updater import get_lists_date
        return {
            "sources": self.list_sources(),
            "egazette_tracker": self._source_manager.state.get("egazette_tracker") or {},
            "lists_date": get_lists_date(),
        }

    def refresh_all_sources(self) -> Dict[str, Any]:
        res = self._source_manager.refresh_all()
        self.reload_index()
        return {"refreshed": len(res), "sources": self.list_sources()}

    def import_source_file(self, source_id: str, raw_bytes: bytes, filename: str) -> Dict[str, Any]:
        ok, msg = self._source_manager.import_source_file(
            source_id,
            raw_bytes,
            filename=filename,
            provenance_notes="Manual user import",
        )
        if ok:
            self.reload_index()
        return {"ok": ok, "message": msg}

    def confirm_source_check(self, action: str, user_id: str, note: str = "") -> Dict[str, Any]:
        from modules.common.source_manager import log_source_event, save_sources_state

        if action == "fatf_user_match":
            st_entry = dict(self._source_manager.state.get("fatf_jurisdictions") or {})
            st_entry["cross_check_status"] = "USER_VERIFIED"
            st_entry["cross_check_note"] = f"User confirmed ({user_id}): IFSCA/FinCEN matches HM Treasury"
            self._source_manager.state["fatf_jurisdictions"] = st_entry
            save_sources_state(self._source_manager.state)
            log_source_event(
                "fatf_jurisdictions",
                "CROSS_CHECK_USER_VERIFIED",
                "",
                "",
                0,
                0,
                "",
                "",
                st_entry["cross_check_note"],
            )
            return {"status": "OK", "action": action}
        self._source_manager.confirm_egazette_checked(user_id, note or "confirmed")
        return {"status": "OK", "action": action}

    def get_record(self, source: str, record_id: str, include_sections: bool = False) -> Optional[Dict[str, Any]]:
        from modules.common.records_store import build_structured_record_sections, get_record as v1_get_record

        rec = v1_get_record(source, record_id)
        if rec is None:
            return None
        if include_sections:
            out = dict(rec)
            out["structured_sections"] = build_structured_record_sections(rec, source_id=source)
            return out
        return rec

    def text_search(
        self,
        query: str,
        source: Optional[str] = None,
        sources: Optional[List[str]] = None,
        match_option: str = "Contains",
        search_field: str = "All fields",
        fold_accents_and_case: bool = True,
        limit: int = 50,
        generate_report: bool = False,
    ) -> Dict[str, Any]:
        selected = sources if sources else ([source] if source and source.lower() != "all" else None)
        res = self._raw_search.search(
            query=query,
            match_option=match_option,
            fold_accents_and_case=fold_accents_and_case,
            search_field=search_field,
            selected_sources=selected,
            limit=limit,
        )
        if generate_report and res.get("status") == "OK":
            from modules.reporting.generator import generate_raw_reports
            from modules.reporting.logger import log_raw_search

            options = {
                "match_option": match_option,
                "search_field": search_field,
                "fold_accents": fold_accents_and_case,
                "sources": selected or [],
            }
            raw_pdf, raw_excel = generate_raw_reports(
                query=query,
                options=options,
                results=res.get("results", []),
            )
            log_raw_search(
                query=query,
                options=options,
                result_count=res.get("total_matches", 0),
                report_file_name=raw_pdf.name,
            )
            res["pdf_path"] = str(raw_pdf)
            res["excel_path"] = str(raw_excel)
        return res

    def evaluate_ownership(
        self,
        target_name: str,
        holdings: List[Dict[str, Any]],
        control_relations: Optional[List[Dict[str, Any]]] = None,
        key_persons: Optional[List[Dict[str, Any]]] = None,
        prepared_by: str = "",
        auto_screen: bool = True,
    ) -> Dict[str, Any]:
        from modules.ownership.models import ControlRelation, Counterparty, Holding, KeyPerson

        cp = Counterparty(name=target_name)
        holding_objs = [
            Holding(
                shareholder_name=h["shareholder_name"],
                entity_name=h.get("entity_name") or target_name,
                share_pct=float(h.get("share_pct") or 0.0),
                voting_pct=float(h["voting_pct"]) if h.get("voting_pct") is not None else None,
                entity_type=h.get("entity_type") or "company",
                holding_type=h.get("holding_type") or "direct",
                id_number=h.get("imo") or h.get("id_number") or "",
                country=h.get("country") or "",
                dob=h.get("dob") or "",
            )
            for h in holdings
        ]
        ctrl_objs = [
            ControlRelation(
                controller_name=c.get("controller_name", ""),
                target_name=c.get("target_name", target_name),
                control_type=c.get("control_type", "board_seat"),
                board_seats=int(c.get("board_seats") or 0),
                total_board_seats=int(c.get("total_board_seats") or 0),
                appointment_power=bool(c.get("appointment_power", False)),
                veto_power=bool(c.get("veto_power", False)),
            )
            for c in (control_relations or [])
        ]
        kp_objs = [
            KeyPerson(
                name=k.get("name", ""),
                role=k.get("role", "director"),
                entity_name=k.get("entity_name") or target_name,
                dob=k.get("dob") or "",
                id_number=k.get("id_number") or "",
            )
            for k in (key_persons or [])
        ]
        res = self._ownership_engine.evaluate(
            counterparty=cp,
            holdings=holding_objs,
            control_relations=ctrl_objs,
            key_persons=kp_objs,
            auto_screen=auto_screen,
        )
        if prepared_by:
            res.prepared_by = prepared_by
        try:
            self._ownership_engine.log_ubo_check(res)
        except Exception as exc:
            logger.debug("Legacy UBO log skipped: %s", exc)
        return {
            "target_name": res.target_name,
            "effective_holdings": res.effective_holdings,
            "natural_person_ubos": res.natural_person_ubos,
            "diligence_triggers": res.diligence_triggers,
            "india_bo_markers": res.india_bo_markers,
            "undisclosed_ownership_pct": res.undisclosed_ownership_pct,
            "depends_on_undisclosed": res.depends_on_undisclosed,
            "validation_errors": res.validation_errors,
            "cycle_detected": res.cycle_detected,
            "ofac_blocked": res.ofac_blocked,
            "ofac_aggregate_pct": res.ofac_aggregate_pct,
            "ofac_verdict": res.ofac_verdict,
            "eu_blocked": res.eu_blocked,
            "eu_verdict": res.eu_verdict,
            "uk_blocked": res.uk_blocked,
            "uk_verdict": res.uk_verdict,
            "un_mha_flags": res.un_mha_flags,
            "bis_affiliate_flags": res.bis_affiliate_flags,
            "structure_risk_indicators": res.structure_risk_indicators,
            "self_declared_share_pct": res.self_declared_share_pct,
            "look_through_summary": res.look_through_summary,
            "prepared_by": res.prepared_by,
            "prepared_at": res.prepared_at,
        }

    def import_ownership_file(self, raw_bytes: bytes, filename: str) -> Dict[str, Any]:
        from modules.ownership.importer import parse_ownership_table
        nodes, warnings = parse_ownership_table(raw_bytes, filename=filename)
        return {
            "holdings": [
                {
                    "shareholder_name": n.name,
                    "entity_name": n.parent_name,
                    "share_pct": n.ownership_pct,
                    "entity_type": n.entity_type,
                    "country": n.country,
                    "dob": n.dob,
                    "id_number": n.id_number,
                    "notes": n.notes,
                }
                for n in nodes
            ],
            "warnings": warnings,
        }

    def bootstrap_ui(self) -> Dict[str, Any]:
        from modules.common.list_updater import ensure_text_search_index, get_lists_date, init_lists_from_seed
        from modules.common.paths import get_index_db_path, get_last_migration_error, get_logs_dir, get_reports_dir
        from modules.common.self_test import run_full_self_test
        from modules.common.settings import get_setting
        from modules.reporting.logger import APP_VERSION, has_user_acknowledged
        from modules.screening.config import PHONETIC_ENABLED

        init_lists_from_seed()
        idx_path = get_index_db_path()
        ensure_text_search_index()
        self_test = run_full_self_test()
        return {
            "acknowledged": has_user_acknowledged(app_version=APP_VERSION),
            "app_version": APP_VERSION,
            "lists_date": get_lists_date(),
            "phonetic_enabled": PHONETIC_ENABLED,
            "display_size": get_setting("display_size", "Medium"),
            "migration_error": get_last_migration_error(),
            "reports_dir": str(get_reports_dir()),
            "logs_dir": str(get_logs_dir()),
            "index_ready": idx_path.is_file() and idx_path.stat().st_size > 1000,
            "self_test_results": self_test,
        }

    def acknowledge(self, app_version: str) -> Dict[str, Any]:
        from modules.reporting.logger import log_acknowledgement
        log_acknowledgement(app_version=app_version)
        return {"acknowledged": True, "app_version": app_version}

    def update_setting(self, key: str, value: str) -> Dict[str, Any]:
        from modules.common.settings import set_setting
        set_setting(key, value)
        return {"key": key, "value": value}

    def log_manual_legacy(self, name: str, source: str, result: str, comment: str = "") -> None:
        try:
            from modules.reporting.logger import log_manual_check
            log_manual_check(name=name, source=source, result=result, comment=comment)
        except Exception as exc:
            logger.debug("Legacy manual check log skipped: %s", exc)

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
        hits: List[Dict[str, Any]] = list(payload.get("sanctions_hits") or [])
        if not hits:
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
            search_type=payload.get("search_type") or "entity",
            inputs={"name": query, "type": payload.get("query_type", "organisation")},
            overall_banner=payload.get("overall_banner") or "Canary build — for evaluation only. Not for screening decisions.",
            source_statuses=self.list_sources(),
            sanctions_hits=hits,
            aviation_hits=payload.get("aviation_hits") or [],
            country_risk_hits=payload.get("country_risk_hits") or [],
            manual_checks=payload.get("manual_checks") or [],
            case_summary=payload.get("case_summary") or None,
            skip_self_check=True,
        )
