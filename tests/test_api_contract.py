"""
OpenAPI-Driven Contract Tests & BRD Annex B Input Safety Tests for Canary API v1.
"""
from pathlib import Path
import pytest
import yaml
from starlette.testclient import TestClient

from canary.adapters.identity.oidc_client import MockOIDCProvider
from canary.interfaces.api.app import ENGINE_VERSION, app

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OPENAPI_PATH = PROJECT_ROOT / "docs" / "api" / "openapi.yaml"

client = TestClient(app)
mock_idp = MockOIDCProvider()


@pytest.fixture(scope="module")
def openapi_spec():
    assert OPENAPI_PATH.exists(), "docs/api/openapi.yaml does not exist"
    with open(OPENAPI_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _auth(sub: str = "screener1", roles=None):
    token = mock_idp.issue_token(sub, roles or ["Screener"])
    return {"Authorization": f"Bearer {token}"}


def test_01_openapi_spec_generated_from_code_and_complete(openapi_spec):
    """Verify docs/api/openapi.yaml matches the live FastAPI app schema and covers all required paths."""
    live_spec = app.openapi()
    assert openapi_spec["openapi"].startswith("3.1")
    assert openapi_spec["info"]["version"] == ENGINE_VERSION
    assert set(openapi_spec["paths"].keys()) == set(live_spec["paths"].keys())

    required_endpoints = [
        "/api/v1/screen",
        "/api/v1/batch",
        "/api/v1/batch/{batch_id}",
        "/api/v1/country",
        "/api/v1/ownership",
        "/api/v1/ownership/{check_id}",
        "/api/v1/records/{source}/{record_id}",
        "/api/v1/search",
        "/api/v1/manual-checks",
        "/api/v1/sources",
        "/api/v1/reports/pdf",
        "/api/v1/reports/excel",
        "/health",
        "/ready",
        "/metrics",
    ]
    for ep in required_endpoints:
        assert ep in openapi_spec["paths"], f"Endpoint {ep} missing from OpenAPI specification"


def test_02_contract_generated_get_endpoints(openapi_spec):
    """Contract-driven check over OpenAPI GET paths without path parameters."""
    headers = _auth("admin_contract", ["Administrator"])
    get_paths = [
        path
        for path, ops in openapi_spec["paths"].items()
        if "get" in ops and "{" not in path
    ]
    assert len(get_paths) >= 6
    for path in get_paths:
        params = {}
        if path == "/api/v1/search":
            params = {"q": "Sberbank"}
        resp = client.get(path, params=params, headers=headers)
        assert resp.status_code == 200, f"GET {path} returned {resp.status_code}: {resp.text}"
        assert resp.headers["x-engine-version"] == ENGINE_VERSION
        assert "x-list-dates" in resp.headers
        assert "Canary build" in resp.headers["x-canary-notice"]
        if "application/json" in resp.headers.get("content-type", ""):
            data = resp.json()
            assert data["engine_version"] == ENGINE_VERSION
            assert isinstance(data["list_dates"], dict)


def test_03_screen_and_country_carry_list_dates_and_version():
    headers = _auth()
    r_screen = client.post("/api/v1/screen", json={"query": "Sberbank", "query_type": "organisation"}, headers=headers)
    assert r_screen.status_code == 200
    d_screen = r_screen.json()
    assert d_screen["engine_version"] == ENGINE_VERSION
    assert isinstance(d_screen["list_dates"], dict)
    assert "us_ofac" in d_screen["list_dates"]

    r_country = client.post("/api/v1/country", json={"country": "North Korea", "iso_code": "KP"}, headers=headers)
    assert r_country.status_code == 200
    d_country = r_country.json()
    assert d_country["iso_code"] == "KP"
    assert d_country["engine_version"] == ENGINE_VERSION
    assert isinstance(d_country["list_dates"], dict)


def test_04_text_search_record_manual_check_and_reports():
    headers = _auth()
    r_search = client.post("/api/v1/search", json={"query": "Sberbank", "limit": 5}, headers=headers)
    assert r_search.status_code == 200
    ds = r_search.json()
    assert ds["status"] == "OK"
    assert ds["engine_version"] == ENGINE_VERSION
    assert "list_dates" in ds

    r_mc = client.post(
        "/api/v1/manual-checks",
        json={"entity_name": "Contract Entity", "source": "us_ofac", "result": "No match", "comment": "Checked"},
        headers=headers,
    )
    assert r_mc.status_code == 200
    assert r_mc.json()["entity_name"] == "Contract Entity"

    r_mc_list = client.get("/api/v1/manual-checks", params={"entity_name": "Contract Entity"}, headers=headers)
    assert r_mc_list.status_code == 200
    assert len(r_mc_list.json()["checks"]) >= 1

    r_rec = client.get("/api/v1/records/us_ofac/18715", headers=headers)
    assert r_rec.status_code in (200, 404)
    assert r_rec.headers["x-engine-version"] == ENGINE_VERSION
    assert "x-list-dates" in r_rec.headers

    report_payload = {
        "query": "Sberbank",
        "lists": {"us_ofac": {"tier": "POTENTIAL_MATCH", "score": 0.779, "matched_name": "Sberbank", "source_id": "18715"}},
    }
    pdf_resp = client.post("/api/v1/reports/pdf", json=report_payload, headers=headers)
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content.startswith(b"%PDF")
    assert pdf_resp.headers["x-engine-version"] == ENGINE_VERSION

    xlsx_resp = client.post("/api/v1/reports/excel", json=report_payload, headers=headers)
    assert xlsx_resp.status_code == 200
    assert "sheet" in xlsx_resp.headers["content-type"]
    assert len(xlsx_resp.content) > 1000


def test_05_brd_annex_b_input_validation_and_problem_details():
    """Verify length, type, IMO check digit, and 0-100 decimal validation with RFC 7807 errors."""
    headers = _auth()

    bad_cases = [
        ("/api/v1/screen", {"query": "   "}),  # blank
        ("/api/v1/screen", {"query": "A" * 201}),  # over max_length 200
        ("/api/v1/screen", {"query": "Sberbank", "query_type": "invalid_type"}),  # invalid enum
        ("/api/v1/screen", {"query": "SIBERIA", "query_type": "vessel", "imo": "IMO 9239451"}),  # bad IMO check digit
        ("/api/v1/screen", {"query": "Sberbank", "threshold": 105.0}),  # > 100
        ("/api/v1/screen", {"query": "Sberbank", "threshold": -1.0}),  # < 0
        ("/api/v1/country", {"country": "Iran", "iso_code": "INVALID"}),  # bad ISO
        ("/api/v1/ownership", {
            "target_name": "Bad Pct Ltd",
            "holdings": [{"shareholder_name": "Owner", "entity_name": "Bad Pct Ltd", "share_pct": 120.0}],
        }),
    ]
    for path, body in bad_cases:
        resp = client.post(path, json=body, headers=headers)
        assert resp.status_code == 422, f"Expected 422 for {path} {body}, got {resp.status_code}"
        assert resp.headers["content-type"] == "application/problem+json"
        err = resp.json()
        assert err["status"] == 422
        assert err["code"] == "VALIDATION_ERROR"
        assert "Traceback" not in str(err)
        assert resp.headers["x-engine-version"] == ENGINE_VERSION


def test_06_request_size_limit_and_rate_limiting(monkeypatch):
    headers = _auth()

    # 1. Request size limit -> 413 Problem Details
    monkeypatch.setenv("CANARY_MAX_REQUEST_BYTES", "1024")
    big_resp = client.post("/api/v1/screen", json={"query": "Sberbank", "extra_pad": "x" * 2000}, headers=headers)
    assert big_resp.status_code == 413
    assert big_resp.headers["content-type"] == "application/problem+json"
    assert big_resp.json()["code"] == "PAYLOAD_TOO_LARGE"
    monkeypatch.delenv("CANARY_MAX_REQUEST_BYTES", raising=False)

    # 2. Rate limiting -> 429 Problem Details
    app.state.rate_limiter.set_limit(2)
    try:
        assert client.get("/api/v1/sources", headers=headers).status_code == 200
        assert client.get("/api/v1/sources", headers=headers).status_code == 200
        rl_resp = client.get("/api/v1/sources", headers=headers)
        assert rl_resp.status_code == 429
        assert rl_resp.headers["content-type"] == "application/problem+json"
        assert rl_resp.json()["code"] == "RATE_LIMIT_EXCEEDED"
        assert "Retry-After" in rl_resp.headers
    finally:
        app.state.rate_limiter.set_limit(None)
