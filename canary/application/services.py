"""Application services coordinating domain rules and ports."""
from typing import Any, Dict, List, Optional

from canary.application.identity.roles import (
    OWNERSHIP_CREATE_ROLES,
    OWNERSHIP_REVIEW_ROLES,
    READ_ROLES,
    SCREEN_ROLES,
    enforce_four_eyes,
    require_any_role,
)
from canary.application.ports import RepositoryPort, ScreeningPort
from canary.domain.models import Actor


class ScreeningService:
    def __init__(self, screening_port: ScreeningPort, repo_port: Optional[RepositoryPort] = None):
        self._screening = screening_port
        self._repo = repo_port

    def screen(self, actor: Actor, query: str, query_type: str = "organisation") -> Dict[str, Any]:
        require_any_role(actor.roles, SCREEN_ROLES, "screen")
        res = self._screening.screen_entity(query, query_type)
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

    def generate_pdf(self, actor: Actor, payload: Dict[str, Any]) -> bytes:
        require_any_role(actor.roles, READ_ROLES, "generate_pdf")
        return self._screening.generate_pdf(payload)

    def generate_excel(self, actor: Actor, payload: Dict[str, Any]) -> bytes:
        require_any_role(actor.roles, READ_ROLES, "generate_excel")
        return self._screening.generate_excel(payload)


class OwnershipService:
    def __init__(self, repo_port: RepositoryPort):
        self._repo = repo_port

    def create_check(self, actor: Actor, target_name: str, holdings: List[Dict[str, Any]]) -> Dict[str, Any]:
        require_any_role(actor.roles, OWNERSHIP_CREATE_ROLES, "create_ownership_check")
        chk = self._repo.create_ownership_check(target_name, actor.user_id, holdings)
        self._repo.append_ownership_audit(
            check_id=chk["id"],
            actor_id=actor.user_id,
            action="CREATE",
            from_status="",
            to_status="DRAFT",
            comment="Created ownership check",
        )
        return chk

    def get_check(self, actor: Actor, check_id: int) -> Optional[Dict[str, Any]]:
        require_any_role(actor.roles, READ_ROLES, "get_ownership_check")
        return self._repo.get_ownership_check(check_id)

    def submit_check(self, actor: Actor, check_id: int) -> Optional[Dict[str, Any]]:
        require_any_role(actor.roles, OWNERSHIP_CREATE_ROLES, "submit_ownership_check")
        chk = self._repo.get_ownership_check(check_id)
        if not chk:
            return None
        updated = self._repo.update_ownership_status(check_id, "PENDING_REVIEW")
        self._repo.append_ownership_audit(
            check_id=check_id,
            actor_id=actor.user_id,
            action="SUBMIT",
            from_status=chk["status"],
            to_status="PENDING_REVIEW",
            comment="Submitted for independent review",
        )
        return updated

    def review_check(self, actor: Actor, check_id: int, decision: str, comment: str = "") -> Optional[Dict[str, Any]]:
        require_any_role(actor.roles, OWNERSHIP_REVIEW_ROLES, "review_ownership_check")
        chk = self._repo.get_ownership_check(check_id)
        if not chk:
            return None
        enforce_four_eyes(chk["preparer_id"], actor.user_id)
        updated = self._repo.update_ownership_status(
            check_id, decision, reviewer_id=actor.user_id, comment=comment
        )
        self._repo.append_ownership_audit(
            check_id=check_id,
            actor_id=actor.user_id,
            action="REVIEW",
            from_status=chk["status"],
            to_status=decision,
            comment=comment,
        )
        return updated
