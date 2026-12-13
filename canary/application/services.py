"""Application services coordinating domain rules and ports."""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from canary.application.identity.roles import (
    ADMIN_ROLES,
    COMPLIANCE_ROLES,
    OWNERSHIP_CREATE_ROLES,
    READ_ROLES,
    SCREEN_ROLES,
    require_any_role,
)
from canary.application.ports import RepositoryPort, ScreeningPort
from canary.domain.models import Actor


class ScreeningService:
    def __init__(self, screening_port: ScreeningPort, repo_port: Optional[RepositoryPort] = None):
        self._screening = screening_port
        self._repo = repo_port

    def screen(
        self,
        actor: Actor,
        query: str,
        query_type: str = "organisation",
        identifiers: Optional[List[str]] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, SCREEN_ROLES, "screen")
        res = self._screening.screen_entity(query, query_type, identifiers=identifiers, **kwargs)
        if self._repo is not None:
            hits_to_log: List[Dict[str, Any]] = []
            top_id = str(res.get("top_source_id") or "")
            for src_id, hit in (res.get("lists") or {}).items():
                if isinstance(hit, dict) and hit.get("tier") not in (None, "NO_MATCH"):
                    hits_to_log.append({
                        "source": src_id,
                        "source_id": str(hit.get("source_id") or ""),
                        "tier": hit.get("tier") or "NO_MATCH",
                        "score": float(hit.get("score") or 0.0),
                        "matched_name": hit.get("matched_name") or "",
                        "primary_name": hit.get("primary_name") or "",
                        "reason": hit.get("reason") or "",
                        "is_top_hit": str(hit.get("source_id") or "") == top_id,
                    })
            self._repo.append_screening_log({
                "user_id": actor.user_id,
                "auth_provider": actor.auth_provider,
                "mode": "screened",
                "search_type": query_type,
                "inputs": query,
                "result": res.get("overall_tier", "NO_MATCH"),
                "score": res.get("max_score", 0.0),
                "duration_ms": res.get("duration_ms", 0),
                "hits": hits_to_log,
            })
        return res

    def check_country(self, actor: Actor, country: str, iso_code: Optional[str] = None) -> Dict[str, Any]:
        require_any_role(actor.roles, SCREEN_ROLES, "country_check")
        res = self._screening.check_country(country, iso_code)
        if self._repo is not None:
            self._repo.append_screening_log({
                "user_id": actor.user_id,
                "auth_provider": actor.auth_provider,
                "mode": "country",
                "search_type": "country",
                "inputs": country or (iso_code or ""),
                "result": res.get("overall_tier", "CLEAR"),
                "score": 0.0,
                "duration_ms": 0,
            })
        return res

    def list_sources(self, actor: Actor) -> List[Dict[str, Any]]:
        require_any_role(actor.roles, READ_ROLES, "list_sources")
        return self._screening.list_sources()

    def get_sources_overview(self, actor: Actor) -> Dict[str, Any]:
        require_any_role(actor.roles, READ_ROLES, "get_sources_overview")
        return self._screening.get_sources_overview()

    def get_record(
        self,
        actor: Actor,
        source: str,
        record_id: str,
        include_sections: bool = False,
    ) -> Optional[Dict[str, Any]]:
        require_any_role(actor.roles, READ_ROLES, "get_record")
        return self._screening.get_record(source, record_id, include_sections=include_sections)

    def text_search(
        self,
        actor: Actor,
        query: str,
        source: Optional[str] = None,
        sources: Optional[List[str]] = None,
        match_option: str = "Contains",
        search_field: str = "All fields",
        fold_accents_and_case: bool = True,
        limit: int = 50,
        generate_report: bool = False,
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, READ_ROLES, "text_search")
        res = self._screening.text_search(
            query,
            source=source,
            sources=sources,
            match_option=match_option,
            search_field=search_field,
            fold_accents_and_case=fold_accents_and_case,
            limit=limit,
            generate_report=generate_report,
        )
        if self._repo is not None and res.get("status") == "OK":
            self._repo.append_screening_log({
                "user_id": actor.user_id,
                "auth_provider": actor.auth_provider,
                "mode": "raw",
                "search_type": "raw_search",
                "inputs": query,
                "result": f"{res.get('total_matches', 0)} hits",
                "score": float(res.get("total_matches", 0)),
                "duration_ms": int(res.get("execution_time_ms") or 0),
            })
        return res

    def save_manual_check(
        self,
        actor: Actor,
        entity_name: str,
        source: str,
        result: str,
        comment: str = "",
        report_file_name: str = "",
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, SCREEN_ROLES, "save_manual_check")
        if self._repo is None:
            raise RuntimeError("Repository not configured")
        return self._repo.save_manual_check(
            user_id=actor.user_id,
            entity_name=entity_name,
            source=source,
            result=result,
            comment=comment,
            report_file_name=report_file_name,
        )

    def list_manual_checks(
        self,
        actor: Actor,
        entity_name: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        require_any_role(actor.roles, READ_ROLES, "list_manual_checks")
        if self._repo is None:
            return []
        return self._repo.list_manual_checks(entity_name=entity_name, limit=limit)

    def generate_pdf(self, actor: Actor, payload: Dict[str, Any]) -> bytes:
        require_any_role(actor.roles, READ_ROLES, "generate_pdf")
        return self._screening.generate_pdf(payload)

    def generate_excel(self, actor: Actor, payload: Dict[str, Any]) -> bytes:
        require_any_role(actor.roles, READ_ROLES, "generate_excel")
        return self._screening.generate_excel(payload)


class OwnershipService:
    def __init__(self, repo_port: RepositoryPort, screening_port: Optional[ScreeningPort] = None):
        self._repo = repo_port
        self._screening = screening_port

    def create_check(
        self,
        actor: Actor,
        target_name: str,
        holdings: List[Dict[str, Any]],
        ofac_verdict: Optional[str] = None,
        control_relations: Optional[List[Dict[str, Any]]] = None,
        key_persons: Optional[List[Dict[str, Any]]] = None,
        evaluate: bool = False,
        auto_screen: bool = True,
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, OWNERSHIP_CREATE_ROLES, "create_ownership_check")
        prepared_at = datetime.now(timezone.utc).isoformat()
        eval_res: Optional[Dict[str, Any]] = None
        resolved_verdict = ofac_verdict
        if evaluate and self._screening is not None:
            eval_res = self._screening.evaluate_ownership(
                target_name=target_name,
                holdings=holdings,
                control_relations=control_relations,
                key_persons=key_persons,
                prepared_by=actor.user_id,
                auto_screen=auto_screen,
            )
            if not resolved_verdict:
                resolved_verdict = (eval_res.get("ofac_verdict") or {}).get("verdict_text") or (
                    "BLOCKED" if eval_res.get("ofac_blocked") else "CLEAR"
                )
        chk = self._repo.create_ownership_check(
            target_name=target_name,
            prepared_by=actor.user_id,
            prepared_at=prepared_at,
            holdings=holdings,
            ofac_verdict=resolved_verdict,
        )
        self._repo.append_ownership_audit(
            check_id=chk["id"],
            actor_id=actor.user_id,
            action="CREATE",
            from_status="",
            to_status="Prepared",
            comment=f"Prepared by {actor.user_id} at {prepared_at}",
        )
        if eval_res is not None:
            chk["evaluation"] = eval_res
        return chk

    def get_check(self, actor: Actor, check_id: int) -> Optional[Dict[str, Any]]:
        require_any_role(actor.roles, READ_ROLES, "get_ownership_check")
        return self._repo.get_ownership_check(check_id)
