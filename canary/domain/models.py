"""Pure domain models for Clearance Check Canary."""
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class Role(str, Enum):
    SCREENER = "Screener"
    COMPLIANCE = "Compliance"
    ADMINISTRATOR = "Administrator"
    AUDITOR = "Auditor"


class PermissionDeniedError(Exception):
    """Raised when an actor lacks the required role for an operation."""


@dataclass(frozen=True)
class Actor:
    user_id: str
    roles: List[Role] = field(default_factory=list)
    auth_provider: str = "oidc"


@dataclass
class OwnershipCheck:
    id: int
    target_name: str
    prepared_by: str
    prepared_at: str = ""
    prepared_record: str = ""
    status: str = "Prepared"
    ofac_verdict: Optional[str] = None
    holdings: List[Dict[str, Any]] = field(default_factory=list)
