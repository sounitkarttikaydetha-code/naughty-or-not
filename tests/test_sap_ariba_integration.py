"""
Tests for Part I: SAP & Ariba Integration (Contract-First, Group Middleware, Mocks Only).
Covers:
1. All contract YAML files exist in docs/integration/ and validate cleanly.
2. End-to-end flow over local mock SAP/Ariba middleware server (127.0.0.1 HTTP):
   - inbound create, name/address/bank/ownership change events
   - clean vendor -> cleared + payment-release cleared
   - LIKELY match -> blocked + auto-opened case -> case disposition False positive -> payment-release cleared
   - POSSIBLE / unscreened -> pending
3. Idempotency replay & conflicting payload rejection.
4. Outbound middleware retries (transient 503 recovery) & Dead-Letter Queue (DLQ) + replay.
5. Append-only integration_events_log enforcement.
6. Reconciliation report accuracy.
"""
import sqlite3
import tempfile
import uuid
from pathlib import Path

import pytest
import yaml
from starlette.testclient import TestClient

from canary.adapters.integration.sap_ariba_mock import (
    MockMiddlewareOutboundAdapter,
    MockSAPAribaMiddlewareServer,
)
from canary.adapters.storage.sqlite_repo import SQLiteRepository
from canary.application.cases import CaseService
from canary.application.integration import IntegrationMiddlewareService
from canary.domain.models import Actor, Role
from canary.interfaces.api import app as api_module

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _auth(sub: str, roles):
    tok = api_module._OIDC.issue_token(sub=sub, roles=roles)
    return {"Authorization": f"Bearer {tok}"}


def test_01_integration_contracts_present_and_middleware_topology_only():
    integ_dir = PROJECT_ROOT / "docs" / "integration"
    for fname in (
        "README.md",
        "inbound_vendor_events.yaml",
        "outbound_screening_status.yaml",
        "payment_release_check.yaml",
    ):
        assert (integ_dir / fname).is_file(), f"Missing contract file: {fname}"

    inbound = yaml.safe_load((integ_dir / "inbound_vendor_events.yaml").read_text(encoding="utf-8"))
    outbound = yaml.safe_load((integ_dir / "outbound_screening_status.yaml").read_text(encoding="utf-8"))
    pay = yaml.safe_load((integ_dir / "payment_release_check.yaml").read_text(encoding="utf-8"))

    ev_enum = set(inbound["components"]["schemas"]["InboundVendorEvent"]["properties"]["event_type"]["enum"])
    assert {
        "vendor.created",
        "vendor.name_changed",
        "vendor.address_changed",
        "vendor.bank_changed",
        "vendor.ownership_changed",
    }.issubset(ev_enum)
    assert set(pay["components"]["schemas"]["PaymentReleaseDecision"]["properties"]["status"]["enum"]) == {
        "cleared",
        "pending",
        "blocked",
    }
    assert "/webhooks/middleware/vendor-status" in outbound["paths"]
    assert "point-to-point" in (integ_dir / "README.md").read_text(encoding="utf-8").lower()


def test_02_sap_ariba_mock_end_to_end_retries_dlq_idempotency_and_reconciliation(monkeypatch, tmp_path):
    """Full end-to-end test against a real local HTTP mock Group middleware server (no external network)."""
    mock_srv = MockSAPAribaMiddlewareServer().start()
    repo = SQLiteRepository(tmp_path / "integ.db")
    case_svc = CaseService(repo, attachment_dir=tmp_path / "att")

    class _MockEngine:
        def screen_entity(self, query, query_type="organisation", identifiers=None, **kwargs):
            q = (query or "").lower()
            if "sanctioned" in q or "sberbank" in q:
                return {"overall_tier": "POTENTIAL_MATCH", "top_source_id": "OFAC-9001", "max_score": 0.97}
            if "ambiguous" in q:
                return {"overall_tier": "POSSIBLE_MATCH_REVIEW", "top_source_id": "EU-202", "max_score": 0.74}
            return {"overall_tier": "NO_MATCH", "top_source_id": "", "max_score": 0.0}

        def evaluate_ownership(self, target_name, holdings, auto_screen=True, **kwargs):
            for h in holdings:
                if "sanctioned" in (h.get("shareholder_name") or "").lower() and float(h.get("share_pct") or 0) >= 50.0:
                    return {"status": "OFAC_50_MATCH", "target_name": target_name}
            return {"status": "CLEAR", "target_name": target_name}

    outbound = MockMiddlewareOutboundAdapter(endpoint_url=mock_srv.base_url, timeout_seconds=2.0)
    integ_svc = IntegrationMiddlewareService(
        repo,
        _MockEngine(),
        case_svc,
        outbound_adapter=outbound,
        max_retries=3,
        retry_backoff_seconds=0.01,
    )

    # Wire isolated instances onto FastAPI module for end-to-end HTTP TestClient test
    monkeypatch.setattr(api_module, "_REPO", repo)
    monkeypatch.setattr(api_module, "_CASE_SVC", case_svc)
    monkeypatch.setattr(api_module, "_INTEGRATION_OUTBOUND", outbound)
    monkeypatch.setattr(api_module, "_INTEGRATION_SVC", integ_svc)

    client = TestClient(api_module.app)
    hdr_scr = _auth("sap_bridge_svc", ["Screener"])
    hdr_comp = _auth("comp_officer", ["Compliance"])

    try:
        # Enforce localhost safety guard
        with pytest.raises(ValueError, match="localhost mock URLs only"):
            MockMiddlewareOutboundAdapter(endpoint_url="https://prod.sap.example.invalid").push_vendor_status({"vendor_id": "X"})

        # 1. Clean SAP vendor created -> cleared + outbound HTTP callback delivered
        ev_clean = {
            "event_id": "SAP-EVT-001",
            "idempotency_key": "IDEM-SAP-001",
            "source_system": "SAP_S4HANA",
            "event_type": "vendor.created",
            "vendor_id": "BP-10001",
            "vendor_name": "Reliable Logistics Pvt Ltd",
            "country": "India",
            "address": "Mumbai",
        }
        r1 = client.post("/api/v1/integration/vendor-events", headers=hdr_scr, json=ev_clean)
        assert r1.status_code == 200, r1.text
        assert r1.json()["screening_status"] == "cleared"
        assert r1.json()["delivery_status"] == "DELIVERED"
        assert r1.json()["idempotent_replay"] is False
        assert mock_srv.received_updates[-1]["vendor_id"] == "BP-10001"

        # Payment release -> cleared
        pay1 = client.post(
            "/api/v1/integration/payment-release",
            headers=hdr_scr,
            json={"vendor_id": "BP-10001", "payment_id": "F110-1001", "amount": 50000, "currency": "INR"},
        )
        assert pay1.status_code == 200
        assert pay1.json()["status"] == "cleared"

        # 2. Idempotency replay -> identical cached outcome, no extra outbound HTTP POST
        before_cnt = len(mock_srv.received_updates)
        r1_dup = client.post("/api/v1/integration/vendor-events", headers=hdr_scr, json=ev_clean)
        assert r1_dup.status_code == 200
        assert r1_dup.json()["idempotent_replay"] is True
        assert len(mock_srv.received_updates) == before_cnt

        # Same idempotency_key with different payload -> 422
        bad_dup = dict(ev_clean, vendor_name="Tampered Vendor Name")
        r1_bad = client.post("/api/v1/integration/vendor-events", headers=hdr_scr, json=bad_dup)
        assert r1_bad.status_code == 422

        # 3. Ariba vendor name_changed -> POTENTIAL_MATCH -> blocked + auto-case -> payment blocked -> False positive clears!
        r2 = client.post(
            "/api/v1/integration/vendor-events",
            headers=hdr_scr,
            json={
                "event_id": "ARIBA-EVT-002",
                "idempotency_key": "IDEM-ARIBA-002",
                "source_system": "SAP_ARIBA",
                "event_type": "vendor.name_changed",
                "vendor_id": "SUP-20002",
                "vendor_name": "Sanctioned Marine Co",
            },
        )
        assert r2.status_code == 200
        case_ref = r2.json()["case_reference"]
        assert r2.json()["screening_status"] == "blocked"
        assert case_ref is not None

        pay_blocked = client.post(
            "/api/v1/integration/payment-release",
            headers=hdr_scr,
            json={"vendor_id": "SUP-20002", "payment_id": "AR-PAY-88"},
        )
        assert pay_blocked.status_code == 200
        assert pay_blocked.json()["status"] == "blocked"
        assert pay_blocked.json()["case_reference"] == case_ref

        # Close case as False positive -> payment-release now returns cleared with case_reference
        disp = client.post(
            f"/api/v1/cases/{case_ref}/dispositions",
            headers=hdr_comp,
            json={"disposition": "False positive", "reason": "Confirmed non-sanctioned subsidiary"},
        )
        assert disp.status_code == 200
        pay_released = client.post(
            "/api/v1/integration/payment-release",
            headers=hdr_scr,
            json={"vendor_id": "SUP-20002", "payment_id": "AR-PAY-88"},
        )
        assert pay_released.status_code == 200
        assert pay_released.json()["status"] == "cleared"
        assert pay_released.json()["case_reference"] == case_ref

        # 4. Ownership change (>=50% sanctioned owner) -> blocked, plus bank_changed + address_changed
        r_own = client.post(
            "/api/v1/integration/vendor-events",
            headers=hdr_scr,
            json={
                "event_id": "SAP-EVT-003",
                "idempotency_key": "IDEM-SAP-003",
                "source_system": "SAP_S4HANA",
                "event_type": "vendor.ownership_changed",
                "vendor_id": "BP-30003",
                "vendor_name": "Clean Holding Subsidiary Ltd",
                "ownership_holdings": [
                    {"shareholder_name": "Sanctioned Parent JSC", "entity_name": "Clean Holding Subsidiary Ltd", "share_pct": 60.0}
                ],
            },
        )
        assert r_own.status_code == 200
        assert r_own.json()["screening_status"] == "blocked"

        # 5. Unscreened vendor -> fail-safe pending
        pay_unk = client.post(
            "/api/v1/integration/payment-release",
            headers=hdr_scr,
            json={"vendor_id": "BP-UNSCREENED", "payment_id": "F110-999"},
        )
        assert pay_unk.status_code == 200
        assert pay_unk.json()["status"] == "pending"

        # 6. Transient failure (2 failures -> succeeds on 3rd attempt = DELIVERED_AFTER_RETRY)
        mock_srv.fail_next_n = 2
        r_retry = client.post(
            "/api/v1/integration/vendor-events",
            headers=hdr_scr,
            json={
                "event_id": "SAP-EVT-004",
                "idempotency_key": "IDEM-SAP-004",
                "source_system": "SAP_S4HANA",
                "event_type": "vendor.bank_changed",
                "vendor_id": "BP-40004",
                "vendor_name": "Stable Export Works",
                "bank_account_iban": "DE89370400440532013000",
            },
        )
        assert r_retry.status_code == 200
        assert r_retry.json()["delivery_status"] == "DELIVERED_AFTER_RETRY"
        assert r_retry.json()["attempts"] == 3

        # 7. Exhausted retries -> DLQ, then recover mock server and replay DLQ
        mock_srv.fail_next_n = 5
        r_dlq = client.post(
            "/api/v1/integration/vendor-events",
            headers=hdr_scr,
            json={
                "event_id": "ARIBA-EVT-005",
                "idempotency_key": "IDEM-ARIBA-005",
                "source_system": "SAP_ARIBA",
                "event_type": "vendor.address_changed",
                "vendor_id": "SUP-50005",
                "vendor_name": "Ambiguous Charter Shipping",
                "address": "Dubai Marina",
            },
        )
        assert r_dlq.status_code == 200
        assert r_dlq.json()["delivery_status"] == "DEAD_LETTERED"
        dlq_id = r_dlq.json()["dlq_id"]
        assert dlq_id is not None

        dlq_list = client.get("/api/v1/integration/dlq?status=DEAD_LETTER", headers=hdr_comp).json()
        assert dlq_list["count"] == 1
        assert dlq_list["items"][0]["dlq_id"] == dlq_id

        # Recover middleware and replay
        mock_srv.fail_next_n = 0
        replay = client.post(f"/api/v1/integration/dlq/{dlq_id}/replay", headers=hdr_comp)
        assert replay.status_code == 200
        assert replay.json()["status"] == "REPLAYED"

        # Outbound status GET check
        st = client.get("/api/v1/integration/vendors/SUP-50005/status", headers=hdr_comp)
        assert st.status_code == 200
        assert st.json()["screening_status"] == "pending"

        # 8. Reconciliation report
        recon = client.get("/api/v1/integration/reconciliation", headers=hdr_comp)
        assert recon.status_code == 200
        rdata = recon.json()
        assert rdata["open_dlq_count"] == 0
        assert rdata["vendor_count"] == 5
        assert rdata["total_events_logged"] >= 5

        # 9. Append-only integration_events_log enforcement
        conn = sqlite3.connect(str(tmp_path / "integ.db"))
        try:
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                conn.execute("UPDATE integration_events_log SET delivery_status = 'HACKED'")
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                conn.execute("DELETE FROM integration_events_log")
        finally:
            conn.close()
    finally:
        mock_srv.stop()
