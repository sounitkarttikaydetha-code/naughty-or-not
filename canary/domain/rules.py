"""Pure domain rules for RBAC enforcement."""
from typing import Iterable, Set
from canary.domain.models import PermissionDeniedError, Role


SCREEN_ROLES: Set[Role] = {
    Role.SCREENER,
    Role.COMPLIANCE,
    Role.ADMINISTRATOR,
}

OWNERSHIP_CREATE_ROLES: Set[Role] = {
    Role.SCREENER,
    Role.COMPLIANCE,
    Role.ADMINISTRATOR,
}

ADMIN_ROLES: Set[Role] = {
    Role.ADMINISTRATOR,
}

COMPLIANCE_ROLES: Set[Role] = {
    Role.COMPLIANCE,
    Role.ADMINISTRATOR,
}

READ_ROLES: Set[Role] = {
    Role.SCREENER,
    Role.COMPLIANCE,
    Role.ADMINISTRATOR,
    Role.AUDITOR,
}


def require_any_role(actor_roles: Iterable[Role], allowed_roles: Set[Role], action: str) -> None:
    """Verify actor holds at least one allowed role for the requested action."""
    if not any(r in allowed_roles for r in actor_roles):
        raise PermissionDeniedError(f"Role not permitted for {action}")
