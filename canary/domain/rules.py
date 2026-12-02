"""Pure domain rules for RBAC and four-eyes enforcement."""
from typing import Iterable, Set
from canary.domain.models import FourEyesViolationError, PermissionDeniedError, Role


SCREEN_ROLES: Set[Role] = {
    Role.SCREENER,
    Role.REVIEWER,
    Role.COMPLIANCE,
    Role.ADMINISTRATOR,
}

OWNERSHIP_CREATE_ROLES: Set[Role] = {
    Role.SCREENER,
    Role.REVIEWER,
    Role.COMPLIANCE,
    Role.ADMINISTRATOR,
}

OWNERSHIP_REVIEW_ROLES: Set[Role] = {
    Role.REVIEWER,
    Role.COMPLIANCE,
    Role.ADMINISTRATOR,
}

READ_ROLES: Set[Role] = {
    Role.SCREENER,
    Role.REVIEWER,
    Role.COMPLIANCE,
    Role.ADMINISTRATOR,
    Role.AUDITOR,
}


def require_any_role(actor_roles: Iterable[Role], allowed_roles: Set[Role], action: str) -> None:
    """Verify actor holds at least one allowed role for the requested action."""
    if not any(r in allowed_roles for r in actor_roles):
        raise PermissionDeniedError(f"Role not permitted for {action}")


def enforce_four_eyes(preparer_id: str, reviewer_id: str) -> None:
    """Enforce four-eyes principle: preparer and reviewer must be distinct."""
    if preparer_id.strip().lower() == reviewer_id.strip().lower():
        raise FourEyesViolationError(
            f"Four-eyes violation: preparer '{preparer_id}' cannot review their own submission."
        )
