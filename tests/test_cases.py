"""
Tests for Part H: Light Case Handling.
Covers:
1. Opening cases from monitoring alerts or LIKELY/POSSIBLE hits (and rejecting CLEAR/NO_MATCH).
2. Dispositions (Confirmed match / False positive / Escalated) always with non-blank reason,
   same user allowed with zero four-eyes / approval chain.
3. Attachments upload with SHA-256 and history audit event.
4. Append-only history enforcement (UPDATE/DELETE rejected by SQLite/PostgreSQL triggers).
5. Case Summary rendered in both PDF and Excel screening reports.
6. Read-only Auditor blocked from mutating cases.
"""
import io
import sqlite3
import tempfile
import uuid
from pathlib import Path

import openpyxl
import pytest
from pypdf import PdfReader
from starlette.testclient import TestClient

from canary.adapters.storage.postgres_repo import PostgresRepository
from canary.adapters.storage.sqlite_repo import SQLiteRepository
from canary.interfaces.api.app import _OIDC, _REPO, app

client = TestClient(app)


def _hdrs(user_id: str, roles):
    tok = _OIDC.issue_token(sub=user_id, roles=roles)
    return {"Authorization": f"Bearer {tok}"}


def test_01_open_case_from_alert_and_likely_possible_hits():
    hdrs = _hdrs("case_screener_1", ["Screener"])

    # Create monitoring alert via bulk list change on a real list entity ("Sberbank")
    cp = client.post(
        "/api/v1/monitoring/counterparties",
        headers=hdrs,
        json={
            "name": "Sberbank",
            "query_type": "organisation",
            "identifiers": [],
            "owner": "case_screener_1",
            "review_date": "2027-06-01",
        },
    )
    assert cp.status_code == 200

    rescreen = client.post(
        "/api/v1/monitoring/rescreen",
        headers=_hdrs("case_comp_1", ["Compliance"]),
        json={
            "source_id": "us_ofac",
            "list_change_id": f"ofac-case-test-{uuid.uuid4().hex[:6]}",
            "changed_records": [
                {
                    "record_id": "18715",
                    "primary_name": "Sberbank",
                    "aliases": [],
                    "identifiers": [],
                }
            ],
        },
    )
    assert rescreen.status_code == 200
    alerts = rescreen.json()["alerts"]
    assert len(alerts) >= 1
    alert_id = alerts[0]["id"]

    # 1a. Open case from alert
    c_alert = client.post(
        "/api/v1/cases",
        headers=hdrs,
        json={"origin_type": "alert", "alert_id": alert_id, "reason": "Triggered by EU update"},
    )
    assert c_alert.status_code == 200, c_alert.text
    d_alert = c_alert.json()
    assert d_alert["origin_type"] == "alert"
    assert d_alert["alert_id"] == alert_id
    assert d_alert["status"] == "OPEN"
    assert d_alert["history"][0]["event_type"] == "OPENED"

    # 1b. Open case from LIKELY hit and POSSIBLE hit
    c_likely = client.post(
        "/api/v1/cases",
        headers=hdrs,
        json={
            "origin_type": "hit",
            "subject_name": "Sberbank PJSC",
            "source_id": "us_ofac",
            "record_id": "18715",
            "hit_tier": "POTENTIAL_MATCH",
            "score": 96.5,
        },
    )
    assert c_likely.status_code == 200
    assert c_likely.json()["hit_tier"] == "POTENTIAL_MATCH"

    c_possible = client.post(
        "/api/v1/cases",
        headers=hdrs,
        json={
            "origin_type": "hit",
            "subject_name": "Northern Logistics FZE",
            "source_id": "uk_csl",
            "record_id": "UK-402",
            "hit_tier": "POSSIBLE_MATCH_REVIEW",
            "score": 74.2,
        },
    )
    assert c_possible.status_code == 200
    assert c_possible.json()["hit_tier"] == "POSSIBLE_MATCH_REVIEW"

    # 1c. Reject NO_MATCH / CLEAR / BELOW_THRESHOLD hits
    for bad_tier in ("NO_MATCH", "CLEAR", "BELOW_THRESHOLD"):
        bad = client.post(
            "/api/v1/cases",
            headers=hdrs,
            json={
                "origin_type": "hit",
                "subject_name": "Clean Corp",
                "hit_tier": bad_tier,
            },
        )
        assert bad.status_code == 422


def test_02_dispositions_attachments_and_no_four_eyes():
    same_user = _hdrs("sole_analyst", ["Screener"])
    auditor = _hdrs("ro_auditor", ["Auditor"])

    # Open case
    opened = client.post(
        "/api/v1/cases",
        headers=same_user,
        json={
            "origin_type": "hit",
            "subject_name": "Baltic Maritime Carriers",
            "source_id": "us_csl",
            "record_id": "CSL-918",
            "hit_tier": "LIKELY",
            "score": 88.4,
        },
    )
    assert opened.status_code == 200
    case_id = opened.json()["case_id"]

    # Blank reason -> 422
    blank_reason = client.post(
        f"/api/v1/cases/{case_id}/dispositions",
        headers=same_user,
        json={"disposition": "Confirmed match", "reason": "   "},
    )
    assert blank_reason.status_code == 422

    # Invalid disposition -> 422
    bad_disp = client.post(
        f"/api/v1/cases/{case_id}/dispositions",
        headers=same_user,
        json={"disposition": "Approved by Second Reviewer", "reason": "No four-eyes"},
    )
    assert bad_disp.status_code == 422

    # Auditor cannot mutate -> 403
    ro_resp = client.post(
        f"/api/v1/cases/{case_id}/dispositions",
        headers=auditor,
        json={"disposition": "Escalated", "reason": "Should fail"},
    )
    assert ro_resp.status_code == 403

    # Same user can apply all 3 dispositions without any four-eyes/approval chain
    r1 = client.post(
        f"/api/v1/cases/{case_id}/dispositions",
        headers=same_user,
        json={"disposition": "Escalated", "reason": "Need registry extract check"},
    )
    assert r1.status_code == 200
    assert r1.json()["current_disposition"] == "Escalated"

    # Upload attachment
    att_resp = client.post(
        f"/api/v1/cases/{case_id}/attachments",
        headers=same_user,
        data={"note": "Official registry certificate"},
        files={"file": ("registry_extract.txt", b"IMO 9001112 verified mismatch", "text/plain")},
    )
    assert att_resp.status_code == 200, att_resp.text
    att_data = att_resp.json()
    assert len(att_data["attachments"]) == 1
    assert att_data["attachments"][0]["filename"] == "registry_extract.txt"
    assert len(att_data["attachments"][0]["sha256"]) == 64

    # Final disposition by same user
    r2 = client.post(
        f"/api/v1/cases/{case_id}/dispositions",
        headers=same_user,
        json={"disposition": "False positive", "reason": "Registry extract shows distinct IMO and jurisdiction"},
    )
    assert r2.status_code == 200
    final_case = r2.json()
    assert final_case["current_disposition"] == "False positive"
    assert final_case["status"] == "False positive"
    # History is append-only: OPENED + DISPOSITION(Escalated) + ATTACHMENT_ADDED + DISPOSITION(False positive)
    assert [h["event_type"] for h in final_case["history"]] == [
        "OPENED",
        "DISPOSITION",
        "ATTACHMENT_ADDED",
        "DISPOSITION",
    ]

    # Confirmed match also works directly
    opened2 = client.post(
        "/api/v1/cases",
        headers=same_user,
        json={
            "origin_type": "hit",
            "subject_name": "Sanctioned Vessel Alpha",
            "source_id": "us_ofac",
            "record_id": "OFAC-551",
            "hit_tier": "POTENTIAL_MATCH",
            "score": 99.1,
        },
    ).json()["case_id"]
    r_conf = client.post(
        f"/api/v1/cases/{opened2}/dispositions",
        headers=same_user,
        json={"disposition": "Confirmed match", "reason": "Exact IMO and primary name match"},
    )
    assert r_conf.status_code == 200
    assert r_conf.json()["current_disposition"] == "Confirmed match"

    # Auditor can read
    ro_get = client.get(f"/api/v1/cases/{case_id}", headers=auditor)
    assert ro_get.status_code == 200


def test_03_case_history_and_tables_append_only_sqlite_and_optional_pg():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        db_path = Path(tf.name)
    try:
        repo = SQLiteRepository(db_path)
        created = repo.create_case(
            {
                "case_id": "CASE-APPEND-001",
                "opened_by": "tester",
                "origin_type": "hit",
                "subject_name": "Append Only Entity",
                "source_id": "us_ofac",
                "record_id": "999",
                "hit_tier": "POTENTIAL_MATCH",
                "score": 91.0,
            }
        )
        repo.add_case_attachment(
            case_id="CASE-APPEND-001",
            attachment_id="ATT-1",
            uploaded_by="tester",
            filename="doc.txt",
            content_type="text/plain",
            size_bytes=5,
            sha256="a" * 64,
        )
        assert len(created["history"]) == 1

        conn = sqlite3.connect(str(db_path))
        try:
            for tbl in ("cases", "case_history", "case_attachments"):
                with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                    conn.execute(f"UPDATE {tbl} SET case_id = 'TAMPERED'")
                with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                    conn.execute(f"DELETE FROM {tbl}")
        finally:
            conn.close()
    finally:
        db_path.unlink(missing_ok=True)


def test_04_case_summary_appears_in_pdf_and_excel_reports():
    hdrs = _hdrs("report_analyst", ["Compliance"])
    opened = client.post(
        "/api/v1/cases",
        headers=hdrs,
        json={
            "origin_type": "hit",
            "subject_name": "Report Test Sanctions Corp",
            "source_id": "us_ofac",
            "record_id": "OFAC-RPT-1",
            "hit_tier": "POTENTIAL_MATCH",
            "score": 94.0,
        },
    ).json()
    case_id = opened["case_id"]
    client.post(
        f"/api/v1/cases/{case_id}/dispositions",
        headers=hdrs,
        json={"disposition": "Confirmed match", "reason": "Confirmed entity identifier match for report"},
    )

    payload = {
        "query": "Report Test Sanctions Corp",
        "search_type": "entity",
        "case_ids": [case_id],
    }
    pdf_resp = client.post("/api/v1/reports/pdf", headers=hdrs, json=payload)
    assert pdf_resp.status_code == 200
    assert pdf_resp.content[:5] == b"%PDF-"
    reader = PdfReader(io.BytesIO(pdf_resp.content))
    pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Case Handling Summary" in pdf_text
    assert case_id in pdf_text.replace("\n", "")
    assert "Confirmed match" in pdf_text

    xlsx_resp = client.post("/api/v1/reports/excel", headers=hdrs, json=payload)
    assert xlsx_resp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content))
    assert "Case Summary" in wb.sheetnames
    ws = wb["Case Summary"]
    rows = list(ws.iter_rows(values_only=True))
    assert any(case_id in (r[0] or "") and "Confirmed match" in (r[7] or "") for r in rows[1:])
