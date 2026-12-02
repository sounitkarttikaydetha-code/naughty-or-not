"""Pure domain models and business rules for Clearance Check Canary."""
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class Role(str, Enum):
    SCREENER = "Screener"
    REVIEWER = "Reviewer"
    COMPLIANCE = "Compliance"
    ADMINISTRATOR = "Administrator"
    AUDITOR = "Auditor"


class PermissionDeniedError(Exception):
    """Raised when an actor lacks the required role for an operation."""


class FourEyesViolationError(Exception):
    """Raised when the preparer of an ownership check attempts to review it."""


@dataclass(frozen=True)
class Actor:
    user_id: str
    roles: List[Role] = field(default_factory=list)
    auth_provider: str = "oidc"


@dataclass
class OwnershipCheck:
    id: int
    target_name: str
    preparer_id: str
    status: str = "DRAFT"
    reviewer_id: Optional[str] = None
    review_comment: Optional[str] = None
    holdings: List[Dict[str, Any]] = field(default_factory=list)
