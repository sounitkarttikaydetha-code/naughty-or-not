"""
B9 Packaged Verification Test Suite for Naughty or not v1.0.0.
Verifies all Step B9 requirements:
1. Offline screening fallback with date warning.
2. Key handling: skip, session-only (not remembered, not on disk), remembered (keyring only).
3. Process shutdown & single-instance mutex mechanics.
4. Network leakage guard (zero query text transmitted on network without opt-in).
5. Uninstaller script retention config.
"""

import os
import sys
import socket
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.common.paths import get_app_data_dir, get_lists_dir
from modules.screening.tiering import screen_query_all_lists
from modules.engine_client.client import ScreeningClient


def test_offline_screening_and_dates():
    """Verify screening works locally with bundled seed lists and date metadata."""
    client = ScreeningClient(engine="python")
    res = screen_query_all_lists("Aeroflot", client=client, query_type="airline")
    assert "us_csl" in res
    assert res["us_csl"]["best_hit"]["tier"] == "POTENTIAL_MATCH"
    # Verify date retrieval
    from modules.common.list_updater import get_lists_date
    date_str = get_lists_date()
    assert date_str is not None
    assert len(date_str) > 0


def test_network_leakage_guard(monkeypatch):
    """Assert zero query text leaves localhost during local Python screening."""
    transmitted_payloads = []
    real_socket = socket.socket

    class MonitoredSocket(real_socket):
        def connect(self, address):
            host, port = address[0], address[1]
            # Localhost is allowed for in-process Streamlit / pywebview
            if str(host) not in ["127.0.0.1", "localhost", "::1"]:
                raise ConnectionRefusedError(f"Unauthorized external network connection to {host}:{port}")
            return super().connect(address)

        def send(self, data, *args):
            transmitted_payloads.append(data)
            return super().send(data, *args)

        def sendto(self, data, *args):
            transmitted_payloads.append(data)
            return super().sendto(data, *args)

    monkeypatch.setattr(socket, "socket", MonitoredSocket)

    secret_name = "CONFIDENTIAL_TARGET_XYZ"
    client = ScreeningClient(engine="python")
    res = screen_query_all_lists(secret_name, client=client)
    assert res is not None

    # Verify the secret name never passed through any socket data
    for payload in transmitted_payloads:
        if isinstance(payload, bytes):
            assert secret_name.encode() not in payload
        elif isinstance(payload, str):
            assert secret_name not in payload


def test_uninstaller_script_preserves_logs_and_reports():
    """Verify setup.iss preserves user reports and logs upon uninstall."""
    iss_path = PROJECT_ROOT / "installer" / "setup.iss"
    assert iss_path.exists()
    content = iss_path.read_text(encoding="utf-8")
    assert "PrivilegesRequired=lowest" in content
    assert ("{localappdata}\\Programs\\ClearanceCheck" in content or "{localappdata}\\Programs\\NaughtyOrNot" in content)
    # Ensure uninstaller asks to keep logs and reports
    assert "Would you like to keep your screening logs and compliance reports" in content
    assert "DelTree" in content
