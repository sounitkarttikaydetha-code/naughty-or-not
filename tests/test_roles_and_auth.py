"""
Test Suite for Identity & 4-Role Governance Verification (Canary v2).
Four-eyes and Reviewer workflow are removed per owner decision; validates:
1. 4 roles (Screener, Compliance, Administrator, Auditor) across endpoints.
2. Auditor read-only restriction (strictly blocked from screening or mutating).
3. Automatic 'Prepared by <user> at <time>' record on ownership checks.
4. Windows fallback identity when OIDC bearer token is omitted.
"""
import pytest
from starlette.testclient import TestClient

from canary.interfaces.api.app import app, ENGINE_VERSION
from canary.adapters.identity.oidc_client import MockOIDCProvider
from canary.application.identity.roles import Role

client = TestClient(app)
mock_idp = MockOIDCProvider()


@pytest.fixture
def auth_headers():
    def _make_headers(sub: str, roles: list):
        token = mock_idp.issue_token(sub=sub, roles=roles)
        return {"Authorization": f"Bearer {token}"}
    return _make_headers


def test_01_screener_permissions_and_prepared_record(auth_headers):
    """Verify Screener can screen and create ownership checks with automatic 'Prepared by' record."""
    headers = auth_headers("screener_alice", [Role.SCREENER.value])

    res_screen = client.post("/api/v1/screen", json={"query": "Sberbank"}, headers=headers)
    assert res_screen.status_code == 200

    res_create = client.post("/api/v1/ownership", json={
        "target_name": "Test Target Ltd",
        "holdings": [{"entity_name": "Test Target Ltd", "shareholder_name": "Owner A", "share_pct": 60.0}],
    }, headers=headers)
    assert res_create.status_code == 200
    data = res_create.json()
    assert data["status"] == "Prepared"
    assert data["prepared_by"] == "screener_alice"
    assert data["prepared_record"].startswith("Prepared by screener_alice at ")

    res_get = client.get(f"/api/v1/ownership/{data['id']}", headers=headers)
    assert res_get.status_code == 200
    assert res_get.json()["prepared_by"] == "screener_alice"


def test_02_four_eyes_and_reviewer_workflow_removed(auth_headers):
    """Verify four-eyes /submit and /review endpoints are removed."""
    headers = auth_headers("compliance_carol", [Role.COMPLIANCE.value])
    res_create = client.post("/api/v1/ownership", json={
        "target_name": "No Four Eyes Corp",
        "holdings": [{"entity_name": "No Four Eyes Corp", "shareholder_name": "Owner X", "share_pct": 55.0}],
    }, headers=headers)
    assert res_create.status_code == 200
    check_id = res_create.json()["id"]

    assert client.post(f"/api/v1/ownership/{check_id}/submit", headers=headers).status_code == 404
    assert client.post(
        f"/api/v1/ownership/{check_id}/review",
        json={"decision": "APPROVED"},
        headers=headers,
    ).status_code == 404


def test_03_auditor_read_only_restriction(auth_headers):
    """Verify Auditor role is strictly read-only: cannot screen or create ownership checks."""
    headers = auth_headers("auditor_bob", [Role.AUDITOR.value])

    res_screen = client.post("/api/v1/screen", json={"query": "Sberbank"}, headers=headers)
    assert res_screen.status_code == 403
    assert "PERMISSION_DENIED" in res_screen.json()["code"]

    res_create = client.post("/api/v1/ownership", json={
        "target_name": "Auditor Target Ltd",
        "holdings": [{"entity_name": "Auditor Target Ltd", "shareholder_name": "Owner", "share_pct": 50.0}],
    }, headers=headers)
    assert res_create.status_code == 403

    assert client.get("/api/v1/sources", headers=headers).status_code == 200
    assert client.get("/metrics", headers=headers).status_code == 200


def test_04_compliance_and_administrator_roles(auth_headers):
    """Verify Compliance and Administrator roles can screen and create checks."""
    headers_comp = auth_headers("compliance_carol", [Role.COMPLIANCE.value])
    headers_admin = auth_headers("admin_dave", [Role.ADMINISTRATOR.value])

    assert client.post("/api/v1/screen", json={"query": "Aeroflot"}, headers=headers_comp).status_code == 200
    assert client.post("/api/v1/screen", json={"query": "Aeroflot"}, headers=headers_admin).status_code == 200


def test_05_windows_user_fallback_labelled():
    """Verify omitting Authorization header falls back to Windows user with Canary headers."""
    resp = client.post("/api/v1/screen", json={"query": "Sberbank"})
    assert resp.status_code == 200
    data = resp.json()
    assert "lists" in data
    assert resp.headers["x-engine-version"] == ENGINE_VERSION
    assert "Canary build" in resp.headers["x-canary-notice"]
