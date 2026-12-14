"""
Test Suite for Part E: Generic OIDC Sign-In (RS256/JWKS Mock), Entra Template,
4-Role RBAC Matrix (Screener, Compliance, Administrator, Auditor) per endpoint,
and Desktop Windows Fallback Identity.
"""
from pathlib import Path
import pytest
import yaml
from starlette.testclient import TestClient

from canary.adapters.identity.oidc_client import LocalMockOIDCProvider
from canary.application.identity.roles import Role
from canary.interfaces.api.app import ENGINE_VERSION, _OIDC, app

PROJECT_ROOT = Path(__file__).resolve().parent.parent
client = TestClient(app)


def _auth(sub: str, roles=None, groups=None):
    tok = _OIDC.issue_token(sub=sub, roles=roles or [], groups=groups)
    return {"Authorization": f"Bearer {tok}"}


def test_01_oidc_rs256_jwks_and_group_mapping():
    """Verify RS256 signed JWT, JWKS discovery, group-to-role mapping, and token rejection cases."""
    disc = client.get("/api/v1/auth/oidc-discovery")
    assert disc.status_code == 200
    body = disc.json()
    assert body["discovery"]["issuer"] == _OIDC.issuer
    assert body["jwks"]["keys"][0]["alg"] == "RS256"

    # Group claim mapping -> Auditor role
    hdrs = _auth("oidc_group_user", roles=[], groups=["grp-auditor"])
    me = client.get("/api/v1/auth/me", headers=hdrs)
    assert me.status_code == 200
    assert me.json()["roles"] == ["Auditor"]
    assert me.json()["auth_provider"] == "oidc"

    # Expired token -> 401
    expired = _OIDC.issue_jwt("expired_u", roles=["Screener"], expires_in_seconds=-120)
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401

    # Tampered signature -> 401
    good = _OIDC.issue_jwt("good_u", roles=["Screener"])
    parts = good.split(".")
    tampered = f"{parts[0]}.{parts[1]}.{'A' * len(parts[2])}"
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tampered}"}).status_code == 401

    # Wrong issuer -> 401
    wrong_iss = _OIDC.issue_jwt("wrong_u", roles=["Screener"], issuer="https://evil.example/")
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {wrong_iss}"}).status_code == 401


def test_02_entra_config_template_placeholders_only():
    """Verify Entra config template exists and contains placeholders only (no real IDs)."""
    cfg_path = PROJECT_ROOT / "config" / "identity.entra.example.yaml"
    assert cfg_path.is_file()
    txt = cfg_path.read_text(encoding="utf-8")
    cfg = yaml.safe_load(txt)
    assert cfg["oidc"]["provider"] == "microsoft_entra_id"
    assert "<ENTRA_TENANT_ID>" in cfg["oidc"]["tenant_id"]
    assert "<ENTRA_APP_CLIENT_ID>" in cfg["oidc"]["client_id"]
    mapped_roles = set(cfg["group_to_role_mapping"].values())
    assert mapped_roles == {"Screener", "Compliance", "Administrator", "Auditor"}


# One test per role per endpoint (4 roles x all protected endpoints)
_ROLE_ENDPOINT_MATRIX = [
    # (role, method, path, payload, expected_allowed)
    # --- GET /metrics ---
    (Role.SCREENER, "GET", "/metrics", None, True),
    (Role.COMPLIANCE, "GET", "/metrics", None, True),
    (Role.ADMINISTRATOR, "GET", "/metrics", None, True),
    (Role.AUDITOR, "GET", "/metrics", None, True),
    # --- GET /api/v1/sources ---
    (Role.SCREENER, "GET", "/api/v1/sources", None, True),
    (Role.COMPLIANCE, "GET", "/api/v1/sources", None, True),
    (Role.ADMINISTRATOR, "GET", "/api/v1/sources", None, True),
    (Role.AUDITOR, "GET", "/api/v1/sources", None, True),
    # --- GET /api/v1/auth/me ---
    (Role.SCREENER, "GET", "/api/v1/auth/me", None, True),
    (Role.COMPLIANCE, "GET", "/api/v1/auth/me", None, True),
    (Role.ADMINISTRATOR, "GET", "/api/v1/auth/me", None, True),
    (Role.AUDITOR, "GET", "/api/v1/auth/me", None, True),
    # --- GET /api/v1/records/{source}/{record_id} ---
    (Role.SCREENER, "GET", "/api/v1/records/us_ofac/18715", None, True),
    (Role.COMPLIANCE, "GET", "/api/v1/records/us_ofac/18715", None, True),
    (Role.ADMINISTRATOR, "GET", "/api/v1/records/us_ofac/18715", None, True),
    (Role.AUDITOR, "GET", "/api/v1/records/us_ofac/18715", None, True),
    # --- POST /api/v1/search ---
    (Role.SCREENER, "POST", "/api/v1/search", {"query": "Sberbank", "limit": 2}, True),
    (Role.COMPLIANCE, "POST", "/api/v1/search", {"query": "Sberbank", "limit": 2}, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/search", {"query": "Sberbank", "limit": 2}, True),
    (Role.AUDITOR, "POST", "/api/v1/search", {"query": "Sberbank", "limit": 2}, True),
    # --- GET /api/v1/manual-checks ---
    (Role.SCREENER, "GET", "/api/v1/manual-checks", None, True),
    (Role.COMPLIANCE, "GET", "/api/v1/manual-checks", None, True),
    (Role.ADMINISTRATOR, "GET", "/api/v1/manual-checks", None, True),
    (Role.AUDITOR, "GET", "/api/v1/manual-checks", None, True),
    # --- POST /api/v1/reports/pdf ---
    (Role.SCREENER, "POST", "/api/v1/reports/pdf", {"query": "Sberbank", "lists": {}}, True),
    (Role.COMPLIANCE, "POST", "/api/v1/reports/pdf", {"query": "Sberbank", "lists": {}}, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/reports/pdf", {"query": "Sberbank", "lists": {}}, True),
    (Role.AUDITOR, "POST", "/api/v1/reports/pdf", {"query": "Sberbank", "lists": {}}, True),
    # --- POST /api/v1/reports/excel ---
    (Role.SCREENER, "POST", "/api/v1/reports/excel", {"query": "Sberbank", "lists": {}}, True),
    (Role.COMPLIANCE, "POST", "/api/v1/reports/excel", {"query": "Sberbank", "lists": {}}, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/reports/excel", {"query": "Sberbank", "lists": {}}, True),
    (Role.AUDITOR, "POST", "/api/v1/reports/excel", {"query": "Sberbank", "lists": {}}, True),
    # --- POST /api/v1/screen (Auditor blocked) ---
    (Role.SCREENER, "POST", "/api/v1/screen", {"query": "Sberbank"}, True),
    (Role.COMPLIANCE, "POST", "/api/v1/screen", {"query": "Sberbank"}, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/screen", {"query": "Sberbank"}, True),
    (Role.AUDITOR, "POST", "/api/v1/screen", {"query": "Sberbank"}, False),
    # --- POST /api/v1/batch (Auditor blocked) ---
    (Role.SCREENER, "POST", "/api/v1/batch", {"queries": [{"query": "Sberbank"}]}, True),
    (Role.COMPLIANCE, "POST", "/api/v1/batch", {"queries": [{"query": "Sberbank"}]}, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/batch", {"queries": [{"query": "Sberbank"}]}, True),
    (Role.AUDITOR, "POST", "/api/v1/batch", {"queries": [{"query": "Sberbank"}]}, False),
    # --- POST /api/v1/country (Auditor blocked) ---
    (Role.SCREENER, "POST", "/api/v1/country", {"country": "Iran", "iso_code": "IR"}, True),
    (Role.COMPLIANCE, "POST", "/api/v1/country", {"country": "Iran", "iso_code": "IR"}, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/country", {"country": "Iran", "iso_code": "IR"}, True),
    (Role.AUDITOR, "POST", "/api/v1/country", {"country": "Iran", "iso_code": "IR"}, False),
    # --- POST /api/v1/manual-checks (Auditor blocked) ---
    (Role.SCREENER, "POST", "/api/v1/manual-checks", {"entity_name": "E1", "source": "us_ofac", "result": "No match"}, True),
    (Role.COMPLIANCE, "POST", "/api/v1/manual-checks", {"entity_name": "E1", "source": "us_ofac", "result": "No match"}, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/manual-checks", {"entity_name": "E1", "source": "us_ofac", "result": "No match"}, True),
    (Role.AUDITOR, "POST", "/api/v1/manual-checks", {"entity_name": "E1", "source": "us_ofac", "result": "No match"}, False),
    # --- POST /api/v1/ownership (Auditor blocked) ---
    (Role.SCREENER, "POST", "/api/v1/ownership", {"target_name": "RoleCo", "holdings": []}, True),
    (Role.COMPLIANCE, "POST", "/api/v1/ownership", {"target_name": "RoleCo", "holdings": []}, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/ownership", {"target_name": "RoleCo", "holdings": []}, True),
    (Role.AUDITOR, "POST", "/api/v1/ownership", {"target_name": "RoleCo", "holdings": []}, False),
    # --- POST /api/v1/admin/reload-index (Compliance & Admin only) ---
    (Role.SCREENER, "POST", "/api/v1/admin/reload-index", None, False),
    (Role.COMPLIANCE, "POST", "/api/v1/admin/reload-index", None, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/admin/reload-index", None, True),
    (Role.AUDITOR, "POST", "/api/v1/admin/reload-index", None, False),
    # --- POST /api/v1/sources/confirm-check (Compliance & Admin only) ---
    (Role.SCREENER, "POST", "/api/v1/sources/confirm-check", {"action": "egazette_confirm", "note": "ok"}, False),
    (Role.COMPLIANCE, "POST", "/api/v1/sources/confirm-check", {"action": "egazette_confirm", "note": "ok"}, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/sources/confirm-check", {"action": "egazette_confirm", "note": "ok"}, True),
    (Role.AUDITOR, "POST", "/api/v1/sources/confirm-check", {"action": "egazette_confirm", "note": "ok"}, False),
    # --- GET /api/v1/cases (All roles) ---
    (Role.SCREENER, "GET", "/api/v1/cases", None, True),
    (Role.COMPLIANCE, "GET", "/api/v1/cases", None, True),
    (Role.ADMINISTRATOR, "GET", "/api/v1/cases", None, True),
    (Role.AUDITOR, "GET", "/api/v1/cases", None, True),
    # --- POST /api/v1/cases (Screener, Compliance, Admin; Auditor 403) ---
    (Role.SCREENER, "POST", "/api/v1/cases", {"origin_type": "hit", "subject_name": "Test Hit Co", "hit_tier": "POSSIBLE_MATCH_REVIEW", "source_id": "us_ofac", "record_id": "999"}, True),
    (Role.COMPLIANCE, "POST", "/api/v1/cases", {"origin_type": "hit", "subject_name": "Test Hit Co", "hit_tier": "POSSIBLE_MATCH_REVIEW", "source_id": "us_ofac", "record_id": "999"}, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/cases", {"origin_type": "hit", "subject_name": "Test Hit Co", "hit_tier": "POSSIBLE_MATCH_REVIEW", "source_id": "us_ofac", "record_id": "999"}, True),
    (Role.AUDITOR, "POST", "/api/v1/cases", {"origin_type": "hit", "subject_name": "Test Hit Co", "hit_tier": "POSSIBLE_MATCH_REVIEW", "source_id": "us_ofac", "record_id": "999"}, False),
    # --- POST /api/v1/cases/{case_id}/dispositions (Screener, Compliance, Admin; Auditor 403) ---
    (Role.SCREENER, "POST", "/api/v1/cases/CASE-NOT-FOUND/dispositions", {"disposition": "Escalated", "reason": "Matrix check"}, True),
    (Role.COMPLIANCE, "POST", "/api/v1/cases/CASE-NOT-FOUND/dispositions", {"disposition": "Escalated", "reason": "Matrix check"}, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/cases/CASE-NOT-FOUND/dispositions", {"disposition": "Escalated", "reason": "Matrix check"}, True),
    (Role.AUDITOR, "POST", "/api/v1/cases/CASE-NOT-FOUND/dispositions", {"disposition": "Escalated", "reason": "Matrix check"}, False),
    # --- Integration Middleware Endpoints ---
    (Role.SCREENER, "POST", "/api/v1/integration/vendor-events", {"event_id": "E-MAT-1", "idempotency_key": "IDEM-MAT-1", "source_system": "SAP_S4HANA", "event_type": "vendor.created", "vendor_id": "V-MAT-1", "vendor_name": "Matrix Clean Vendor"}, True),
    (Role.COMPLIANCE, "POST", "/api/v1/integration/vendor-events", {"event_id": "E-MAT-1", "idempotency_key": "IDEM-MAT-1", "source_system": "SAP_S4HANA", "event_type": "vendor.created", "vendor_id": "V-MAT-1", "vendor_name": "Matrix Clean Vendor"}, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/integration/vendor-events", {"event_id": "E-MAT-1", "idempotency_key": "IDEM-MAT-1", "source_system": "SAP_S4HANA", "event_type": "vendor.created", "vendor_id": "V-MAT-1", "vendor_name": "Matrix Clean Vendor"}, True),
    (Role.AUDITOR, "POST", "/api/v1/integration/vendor-events", {"event_id": "E-MAT-1", "idempotency_key": "IDEM-MAT-1", "source_system": "SAP_S4HANA", "event_type": "vendor.created", "vendor_id": "V-MAT-1", "vendor_name": "Matrix Clean Vendor"}, False),
    (Role.SCREENER, "GET", "/api/v1/integration/vendors/V-MAT-NONE/status", None, True),
    (Role.COMPLIANCE, "GET", "/api/v1/integration/vendors/V-MAT-NONE/status", None, True),
    (Role.ADMINISTRATOR, "GET", "/api/v1/integration/vendors/V-MAT-NONE/status", None, True),
    (Role.AUDITOR, "GET", "/api/v1/integration/vendors/V-MAT-NONE/status", None, True),
    (Role.SCREENER, "POST", "/api/v1/integration/payment-release", {"vendor_id": "V-MAT-NONE", "payment_id": "PAY-1"}, True),
    (Role.COMPLIANCE, "POST", "/api/v1/integration/payment-release", {"vendor_id": "V-MAT-NONE", "payment_id": "PAY-1"}, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/integration/payment-release", {"vendor_id": "V-MAT-NONE", "payment_id": "PAY-1"}, True),
    (Role.AUDITOR, "POST", "/api/v1/integration/payment-release", {"vendor_id": "V-MAT-NONE", "payment_id": "PAY-1"}, True),
    (Role.SCREENER, "GET", "/api/v1/integration/dlq", None, True),
    (Role.COMPLIANCE, "GET", "/api/v1/integration/dlq", None, True),
    (Role.ADMINISTRATOR, "GET", "/api/v1/integration/dlq", None, True),
    (Role.AUDITOR, "GET", "/api/v1/integration/dlq", None, True),
    (Role.SCREENER, "POST", "/api/v1/integration/dlq/DLQ-NOT-FOUND/replay", None, True),
    (Role.COMPLIANCE, "POST", "/api/v1/integration/dlq/DLQ-NOT-FOUND/replay", None, True),
    (Role.ADMINISTRATOR, "POST", "/api/v1/integration/dlq/DLQ-NOT-FOUND/replay", None, True),
    (Role.AUDITOR, "POST", "/api/v1/integration/dlq/DLQ-NOT-FOUND/replay", None, False),
    (Role.SCREENER, "GET", "/api/v1/integration/reconciliation", None, True),
    (Role.COMPLIANCE, "GET", "/api/v1/integration/reconciliation", None, True),
    (Role.ADMINISTRATOR, "GET", "/api/v1/integration/reconciliation", None, True),
    (Role.AUDITOR, "GET", "/api/v1/integration/reconciliation", None, True),
]


@pytest.mark.parametrize("role,method,path,payload,expected_allowed", _ROLE_ENDPOINT_MATRIX)
def test_03_role_matrix_per_endpoint(role, method, path, payload, expected_allowed):
    """Enforce exact 4-role permissions across all endpoints (one test per role per endpoint)."""
    hdrs = _auth(f"user_{role.value.lower()}", [role.value])
    if method == "GET":
        resp = client.get(path, headers=hdrs)
    else:
        resp = client.post(path, json=payload, headers=hdrs)

    if expected_allowed:
        assert resp.status_code in (200, 404), f"{role.value} {method} {path} unexpectedly returned {resp.status_code}: {resp.text}"
    else:
        assert resp.status_code == 403, f"{role.value} {method} {path} should be 403, got {resp.status_code}"
        assert resp.json()["code"] == "PERMISSION_DENIED"


def test_04_desktop_windows_fallback_labelled_and_server_mode_blocks_anon(monkeypatch):
    """Verify desktop fallback labels Windows user clearly, while server mode requires Bearer token."""
    monkeypatch.delenv("DEPLOYMENT_MODE", raising=False)
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    data = me.json()
    assert data["auth_provider"].startswith("windows_fallback")
    assert "Windows desktop user:" in data["identity_label"]
    assert me.headers["x-engine-version"] == ENGINE_VERSION

    monkeypatch.setenv("DEPLOYMENT_MODE", "server")
    me_srv = client.get("/api/v1/auth/me")
    assert me_srv.status_code == 401
