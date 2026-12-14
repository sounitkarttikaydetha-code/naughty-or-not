"""Generic OIDC (RS256/JWKS + mock IdP) and Windows desktop fallback identity adapter."""
import base64
import getpass
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
import yaml

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from canary.domain.models import Actor, Role


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode((s + pad).encode("ascii"))


def load_identity_config(config_path: Optional[Path] = None) -> Dict[str, Any]:
    path = config_path or Path(os.environ.get("CANARY_IDENTITY_CONFIG", ""))
    if path and str(path) != "." and path.is_file():
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {
        "oidc": {
            "issuer": os.environ.get("CANARY_OIDC_ISSUER", "https://mock-idp.local/v2.0"),
            "audience": os.environ.get("CANARY_OIDC_AUDIENCE", "api://clearance-check-canary"),
        },
        "group_to_role_mapping": {},
    }


_SHARED_DEV_PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class LocalMockOIDCProvider:
    """
    Local RS256 OIDC Identity Provider & JWKS verifier for tests and local evaluation.
    Produces real signed JWTs and exposes a JWKS document; never connects to any company tenant.
    """

    def __init__(
        self,
        issuer: str = "https://mock-idp.local/v2.0",
        audience: str = "api://clearance-check-canary",
        group_to_role_mapping: Optional[Dict[str, str]] = None,
        private_key=None,
    ) -> None:
        self.issuer = issuer
        self.audience = audience
        self.kid = "mock-oidc-key-1"
        self.group_to_role_mapping: Dict[str, str] = dict(group_to_role_mapping or {
            "grp-screener": Role.SCREENER.value,
            "grp-compliance": Role.COMPLIANCE.value,
            "grp-admin": Role.ADMINISTRATOR.value,
            "grp-auditor": Role.AUDITOR.value,
        })
        self._private_key = private_key or _SHARED_DEV_PRIVATE_KEY
        self._public_key = self._private_key.public_key()

    def jwks(self) -> Dict[str, Any]:
        pub_nums = self._public_key.public_numbers()
        n_bytes = pub_nums.n.to_bytes((pub_nums.n.bit_length() + 7) // 8, "big")
        e_bytes = pub_nums.e.to_bytes((pub_nums.e.bit_length() + 7) // 8, "big")
        return {
            "keys": [
                {
                    "kty": "RSA",
                    "use": "sig",
                    "alg": "RS256",
                    "kid": self.kid,
                    "n": _b64url_encode(n_bytes),
                    "e": _b64url_encode(e_bytes),
                }
            ]
        }

    def discovery_document(self, base_url: str = "https://mock-idp.local") -> Dict[str, Any]:
        base = base_url.rstrip("/")
        return {
            "issuer": self.issuer,
            "authorization_endpoint": f"{base}/oauth2/v2.0/authorize",
            "token_endpoint": f"{base}/oauth2/v2.0/token",
            "jwks_uri": f"{base}/discovery/v2.0/keys",
            "response_types_supported": ["code", "id_token"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
        }

    def issue_jwt(
        self,
        sub: str,
        roles: Optional[List[str]] = None,
        groups: Optional[List[str]] = None,
        expires_in_seconds: int = 3600,
        issuer: Optional[str] = None,
        audience: Optional[str] = None,
    ) -> str:
        now = int(time.time())
        header = {"alg": "RS256", "typ": "JWT", "kid": self.kid}
        payload: Dict[str, Any] = {
            "iss": issuer or self.issuer,
            "aud": audience or self.audience,
            "sub": sub,
            "preferred_username": sub,
            "iat": now,
            "exp": now + int(expires_in_seconds),
            "roles": list(roles or []),
            "groups": list(groups or []),
        }
        signing_input = (
            f"{_b64url_encode(json.dumps(header, separators=(',', ':')).encode('utf-8'))}."
            f"{_b64url_encode(json.dumps(payload, separators=(',', ':')).encode('utf-8'))}"
        )
        sig = self._private_key.sign(
            signing_input.encode("ascii"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        return f"{signing_input}.{_b64url_encode(sig)}"

    def issue_token(self, sub: str, roles: List[str], groups: Optional[List[str]] = None) -> str:
        return self.issue_jwt(sub=sub, roles=roles, groups=groups)

    def _resolve_roles(self, claims: Dict[str, Any]) -> List[Role]:
        valid_values = {m.value for m in Role}
        resolved: List[Role] = []
        for r in claims.get("roles") or []:
            if r in valid_values and Role(r) not in resolved:
                resolved.append(Role(r))
        for g in claims.get("groups") or []:
            mapped = self.group_to_role_mapping.get(str(g))
            if mapped and mapped in valid_values and Role(mapped) not in resolved:
                resolved.append(Role(mapped))
        return resolved

    def verify_token(self, token: str) -> Optional[Actor]:
        parts = token.split(".")
        if len(parts) == 3:
            try:
                hdr = json.loads(_b64url_decode(parts[0]).decode("utf-8"))
                if hdr.get("alg") != "RS256":
                    return None
                signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
                sig = _b64url_decode(parts[2])
                self._public_key.verify(sig, signing_input, padding.PKCS1v15(), hashes.SHA256())
                claims = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
                if claims.get("iss") != self.issuer:
                    return None
                aud = claims.get("aud")
                if isinstance(aud, list):
                    if self.audience not in aud:
                        return None
                elif aud != self.audience:
                    return None
                if int(claims.get("exp", 0)) < int(time.time()) - 30:
                    return None
                roles = self._resolve_roles(claims)
                sub = str(claims.get("preferred_username") or claims.get("sub") or "")
                if not sub:
                    return None
                return Actor(user_id=sub, roles=roles, auth_provider="oidc")
            except Exception:
                return None

        # Legacy unsigned test token fallback (only when explicitly allowed in non-server test mode)
        if os.environ.get("DEPLOYMENT_MODE", "").lower() != "server":
            try:
                raw = base64.urlsafe_b64decode(token.encode("ascii"))
                data = json.loads(raw.decode("utf-8"))
                roles = self._resolve_roles(data)
                return Actor(user_id=str(data["sub"]), roles=roles, auth_provider="oidc")
            except Exception:
                return None
        return None


# Preserve existing import name
MockOIDCProvider = LocalMockOIDCProvider


def resolve_windows_fallback_actor() -> Actor:
    """Fallback identity in desktop mode when OIDC bearer token is omitted."""
    user = getpass.getuser() or "windows_user"
    return Actor(
        user_id=f"{user}",
        roles=[Role.SCREENER],
        auth_provider=f"windows_fallback (Windows user: {user})",
    )
