"""Mock OIDC token provider and Windows fallback identity adapter."""
import base64
import getpass
import json
from typing import List, Optional

from canary.domain.models import Actor, Role


class MockOIDCProvider:
    """Deterministic local OIDC token issuer/verifier for Canary tests and dev."""

    def issue_token(self, sub: str, roles: List[str]) -> str:
        payload = json.dumps({"sub": sub, "roles": roles}).encode("utf-8")
        return base64.urlsafe_b64encode(payload).decode("ascii")

    def verify_token(self, token: str) -> Optional[Actor]:
        try:
            raw = base64.urlsafe_b64decode(token.encode("ascii"))
            data = json.loads(raw.decode("utf-8"))
            roles = [Role(r) for r in data.get("roles", []) if r in {m.value for m in Role}]
            return Actor(user_id=str(data["sub"]), roles=roles, auth_provider="oidc")
        except Exception:
            return None


def resolve_windows_fallback_actor() -> Actor:
    """Fallback identity when OIDC bearer token is omitted."""
    user = getpass.getuser() or "windows_user"
    return Actor(user_id=user, roles=[Role.SCREENER], auth_provider="windows_fallback")
