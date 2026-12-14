"""
Tests for Part G: Saved Counterparties, Incremental Re-Screen on List Change (No Alert Storms),
Pluggable Notifiers (In-App Inbox + Local Mock SMTP Server), and Batch Upload Controls.
"""
import hashlib
import io
import socket
import threading
import zipfile
from pathlib import Path
import openpyxl
import pytest
from starlette.testclient import TestClient

from canary.adapters.identity.oidc_client import MockOIDCProvider
from canary.adapters.notifications.in_app_notifier import InAppInboxNotifier
from canary.adapters.notifications.smtp_notifier import SMTPMailNotifier
from canary.adapters.storage.sqlite_repo import SQLiteRepository
from canary.application.monitoring import MonitoringService
from canary.domain.models import Actor, Role
from canary.interfaces.api.app import app

client = TestClient(app)
mock_idp = MockOIDCProvider()


def _hdrs(sub="comp_g", roles=None):
    tok = mock_idp.issue_token(sub, roles or ["Compliance"])
    return {"Authorization": f"Bearer {tok}"}


class _MockSMTPServer:
    """Minimal RFC 5321 mock SMTP server listening on localhost for offline testing."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.messages = []
        self._stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass

    def _serve(self):
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                break
            with conn:
                conn.sendall(b"220 mock-smtp.local ESMTP\r\n")
                in_data = False
                data_lines = []
                buf = b""
                while True:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                    while b"\r\n" in buf:
                        line, buf = buf.split(b"\r\n", 1)
                        text = line.decode("utf-8", errors="replace")
                        if in_data:
                            if text == ".":
                                self.messages.append("\r\n".join(data_lines))
                                in_data = False
                                data_lines = []
                                conn.sendall(b"250 OK\r\n")
                            else:
                                data_lines.append(text)
                        else:
                            up = text.upper()
                            if up.startswith("EHLO") or up.startswith("HELO"):
                                conn.sendall(b"250-mock-smtp.local\r\n250 OK\r\n")
                            elif up.startswith("MAIL FROM") or up.startswith("RCPT TO"):
                                conn.sendall(b"250 OK\r\n")
                            elif up == "DATA":
                                in_data = True
                                conn.sendall(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                            elif up == "QUIT":
                                conn.sendall(b"221 Bye\r\n")
                                return
                            else:
                                conn.sendall(b"250 OK\r\n")


def test_01_counterparty_register_and_incremental_rescreen_no_alert_storm(tmp_path):
    """Bulk list change re-screens only affected counterparties and prevents duplicate alert storms."""
    repo = SQLiteRepository(tmp_path / "mon.db")
    inbox = InAppInboxNotifier()

    class _StubScreening:
        def __init__(self):
            self.calls = []
        def screen_entity(self, query, query_type="organisation", identifiers=None, **kwargs):
            self.calls.append(query)
            if "Sberbank" in query or "Sanctioned Bulk" in query:
                return {"overall_tier": "POTENTIAL_MATCH", "top_source_id": "REC-999", "max_score": 0.95}
            return {"overall_tier": "NO_MATCH", "top_source_id": "", "max_score": 0.0}
        def check_country(self, *a, **kw): return {}
        def list_sources(self): return []
        def get_sources_overview(self): return {}
        def get_record(self, *a, **kw): return None
        def text_search(self, *a, **kw): return {}
        def evaluate_ownership(self, *a, **kw): return {}
        def generate_pdf(self, *a, **kw): return b""
        def generate_excel(self, *a, **kw): return b""

    stub = _StubScreening()
    svc = MonitoringService(repo, stub, notifiers=[inbox])
    actor = Actor("comp_user", [Role.COMPLIANCE])

    # Register 205 counterparties: 5 affected, 200 unaffected
    for i in range(200):
        svc.register_counterparty(actor, f"Clean Indian Vendor {i}", f"owner{i}@example.invalid", "2027-06-01")
    for j in range(5):
        svc.register_counterparty(actor, f"Sanctioned Bulk Entity {j}", "risk@example.invalid", "2027-06-01", identifiers=[f"ID-{j}"])

    # Simulate a bulk list change of 60 records affecting only the 5 matching counterparties
    changed_records = [
        {"record_id": f"REC-{k}", "primary_name": f"Unrelated Foreign Org {k}", "aliases": [], "identifiers": []}
        for k in range(55)
    ] + [
        {"record_id": "REC-999", "primary_name": f"Sanctioned Bulk Entity {j}", "aliases": [], "identifiers": [f"ID-{j}"]}
        for j in range(5)
    ]

    summary1 = svc.rescreen_on_list_change(actor, "us_ofac", "CHG-20261214-01", changed_records)
    assert summary1["total_counterparties"] == 205
    assert summary1["affected_screened"] == 5
    assert summary1["skipped_unaffected"] == 200
    assert summary1["alerts_raised"] == 5
    assert len(inbox.inbox) == 5
    for alert in summary1["alerts"]:
        assert alert["list_change_id"] == "CHG-20261214-01"
        assert alert["record_id"] == "REC-999"

    # Re-running the same bulk list change must NOT cause duplicate alert storms
    summary2 = svc.rescreen_on_list_change(actor, "us_ofac", "CHG-20261214-01", changed_records)
    assert summary2["alerts_raised"] == 0
    assert len(inbox.inbox) == 5


def test_02_smtp_notifier_with_local_mock_smtp_server():
    """Verify email alert adapter delivers structured alert over a local mock SMTP server."""
    srv = _MockSMTPServer().start()
    try:
        notifier = SMTPMailNotifier(host="127.0.0.1", port=srv.port)
        notifier.notify({
            "counterparty_name": "Sanctioned Test Co",
            "owner": "analyst@example.invalid",
            "source_id": "us_ofac",
            "list_change_id": "CHG-42",
            "record_id": "18715",
            "previous_tier": "NO_MATCH",
            "new_tier": "POTENTIAL_MATCH",
            "score": 0.9123,
        })
        assert len(srv.messages) == 1
        body = srv.messages[0]
        assert "Sanctioned Test Co" in body
        assert "CHG-42" in body
        assert "18715" in body
        assert "POTENTIAL_MATCH" in body
    finally:
        srv.stop()


def test_03_monitoring_api_endpoints():
    hdrs = _hdrs("comp_api", ["Compliance"])
    r_reg = client.post(
        "/api/v1/monitoring/counterparties",
        json={
            "name": "Sberbank",
            "query_type": "organisation",
            "identifiers": ["18715"],
            "owner": "ops_owner@example.invalid",
            "review_date": "2027-01-15",
        },
        headers=hdrs,
    )
    assert r_reg.status_code == 200

    r_rescreen = client.post(
        "/api/v1/monitoring/rescreen",
        json={
            "source_id": "us_ofac",
            "list_change_id": "OFAC-2026-12",
            "changed_records": [
                {"record_id": "18715", "primary_name": "Sberbank", "identifiers": ["18715"]}
            ],
        },
        headers=hdrs,
    )
    assert r_rescreen.status_code == 200
    assert r_rescreen.json()["alerts_raised"] >= 1

    r_alerts = client.get("/api/v1/monitoring/alerts", headers=hdrs)
    assert r_alerts.status_code == 200
    assert len(r_alerts.json()["alerts"]) >= 1


def test_04_batch_upload_csv_xlsx_audit_log_and_excel_export():
    hdrs = _hdrs("batch_user", ["Screener"])

    # 1. Valid CSV upload -> logged & downloadable as Excel
    csv_bytes = b"name,type,identifiers\nSberbank,organisation,18715\nClean Vendor Ltd,organisation,\n"
    expected_sha = hashlib.sha256(csv_bytes).hexdigest()

    r_up = client.post(
        "/api/v1/batch/upload",
        files={"file": ("vendors.csv", csv_bytes, "text/csv")},
        headers=hdrs,
    )
    assert r_up.status_code == 200
    data = r_up.json()
    assert data["row_count"] == 2
    assert data["file_sha256"] == expected_sha
    batch_id = data["batch_id"]

    r_exp = client.get(f"/api/v1/batch/{batch_id}/export", headers=hdrs)
    assert r_exp.status_code == 200
    assert "sheet" in r_exp.headers["content-type"]
    wb = openpyxl.load_workbook(io.BytesIO(r_exp.content))
    rows = list(wb.active.iter_rows(values_only=True))
    assert len(rows) == 3  # header + 2 rows

    # 2. Valid clean XLSX upload
    wb_in = openpyxl.Workbook()
    wb_in.active.append(["name", "type"])
    wb_in.active.append(["Aeroflot", "airline"])
    buf_in = io.BytesIO()
    wb_in.save(buf_in)
    r_xlsx = client.post(
        "/api/v1/batch/upload",
        files={"file": ("airlines.xlsx", buf_in.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=hdrs,
    )
    assert r_xlsx.status_code == 200
    assert r_xlsx.json()["row_count"] == 1


def test_05_batch_upload_rejects_macros_oversize_overrows_and_feature_flag(monkeypatch):
    hdrs = _hdrs("batch_guard", ["Screener"])

    # 1. Reject .xlsm extension
    r_xlsm = client.post(
        "/api/v1/batch/upload",
        files={"file": ("macros.xlsm", b"dummy", "application/octet-stream")},
        headers=hdrs,
    )
    assert r_xlsm.status_code == 422

    # 2. Reject .xlsx containing vbaProject.bin macro payload
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("xl/vbaProject.bin", b"FAKE_VBA_MACRO")
    r_macro = client.post(
        "/api/v1/batch/upload",
        files={"file": ("sneaky.xlsx", zbuf.getvalue(), "application/octet-stream")},
        headers=hdrs,
    )
    assert r_macro.status_code == 422
    assert "macro" in r_macro.json()["detail"].lower()

    # 3. Reject > 5,000 rows
    big_csv = "name\n" + "\n".join(f"Vendor {i}" for i in range(5001))
    r_rows = client.post(
        "/api/v1/batch/upload",
        files={"file": ("too_many.csv", big_csv.encode("utf-8"), "text/csv")},
        headers=hdrs,
    )
    assert r_rows.status_code == 422
    assert "5000" in r_rows.json()["detail"]

    # 4. Feature flag off -> switches batch upload & export off completely
    monkeypatch.setenv("CANARY_BATCH_SCREENING_ENABLED", "false")
    r_off = client.post(
        "/api/v1/batch/upload",
        files={"file": ("ok.csv", b"name\nSberbank\n", "text/csv")},
        headers=hdrs,
    )
    assert r_off.status_code == 403
    assert "disabled" in r_off.json()["detail"].lower()
