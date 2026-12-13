"""Application services coordinating domain rules and ports."""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from canary.application.identity.roles import (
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
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, SCREEN_ROLES, "screen")
        res = self._screening.screen_entity(query, query_type, identifiers=identifiers)
        if self._repo is not None:
            self._repo.append_screening_log({
                "user_id": actor.user_id,
                "auth_provider": actor.auth_provider,
                "inputs": query,
                "result": res.get("overall_tier", "NO_MATCH"),
                "score": res.get("max_score", 0.0),
                "duration_ms": res.get("duration_ms", 0),
            })
        return res

    def check_country(self, actor: Actor, country: str, iso_code: Optional[str] = None) -> Dict[str, Any]:
        require_any_role(actor.roles, SCREEN_ROLES, "country_check")
        return self._screening.check_country(country, iso_code)

    def list_sources(self, actor: Actor) -> List[Dict[str, Any]]:
        require_any_role(actor.roles, READ_ROLES, "list_sources")
        return self._screening.list_sources()

    def get_record(self, actor: Actor, source: str, record_id: str) -> Optional[Dict[str, Any]]:
        require_any_role(actor.roles, READ_ROLES, "get_record")
        return self._screening.get_record(source, record_id)

    def text_search(
        self,
        actor: Actor,
        query: str,
        source: Optional[str] = None,
        search_field: str = "All fields",
        limit: int = 50,
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, READ_ROLES, "text_search")
        return self._screening.text_search(query, source=source, search_field=search_field, limit=limit)

    def generate_pdf(self, actor: Actor, payload: Dict[str, Any]) -> bytes:
        require_any_role(actor.roles, READ_ROLES, "generate_pdf")
        return self._screening.generate_pdf(payload)

    def generate_excel(self, actor: Actor, payload: Dict[str, Any]) -> bytes:
        require_any_role(actor.roles, READ_ROLES, "generate_excel")
        return self._screening.generate_excel(payload)


class OwnershipService:
    def __init__(self, repo_port: RepositoryPort):
        self._repo = repo_port

    def create_check(
        self,
        actor: Actor,
        target_name: str,
        holdings: List[Dict[str, Any]],
        ofac_verdict: Optional[str] = None,
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, OWNERSHIP_CREATE_ROLES, "create_ownership_check")
        prepared_at = datetime.now(timezone.utc).isoformat()
        chk = self._repo.create_ownership_check(
            target_name=target_name,
            prepared_by=actor.user_id,
            prepared_at=prepared_at,
            holdings=holdings,
            ofac_verdict=ofac_verdict,
        )
        self._repo.append_ownership_audit(
            check_id=chk["id"],
            actor_id=actor.user_id,
            action="CREATE",
            from_status="",
            to_status="Prepared",
            comment=f"Prepared by {actor.user_id} at {prepared_at}",
        )
        return chk

    def get_check(self, actor: Actor, check_id: int) -> Optional[Dict[str, Any]]:
        require_any_role(actor.roles, READ_ROLES, "get_ownership_check")
        return self._repo.get_ownership_check(check_id)
