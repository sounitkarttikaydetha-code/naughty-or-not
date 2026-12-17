"""Tests for official mirrors, automatic discovery of moved files, and admin-approved routes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

import modules.common.source_manager as sm_mod
from modules.common.source_manager import (
    SourceManager,
    STATE_ADDRESS_CHANGED,
    STATE_OK,
    STATE_STALE,
    STATE_FAILED_NO_COPY,
    save_sources_state,
)


VALID_CSV = b"id,name,type\n" + b"\n".join(
    f"{i},Test Entity {i},Entity".encode("utf-8") for i in range(1, 25)
)
BAD_CSV = b"wrong_col\n1\n2\n"


class _RouteFixtureHandler(BaseHTTPRequestHandler):
    scenario = "primary_404_mirror_ok"
    requests_log: list = []

    def log_message(self, format, *args):
        return

    def do_GET(self):
        _RouteFixtureHandler.requests_log.append(self.path)
        sc = _RouteFixtureHandler.scenario
        host = f"http://127.0.0.1:{self.server.server_port}"

        if self.path == "/landing":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            if sc == "moved_on_subpage":
                self.wfile.write(
                    b'<html><body><a href="/sub-downloads">Sanctions Downloads</a>'
                    b'<a href="https://evil.example.com/sdn.csv">External Copy</a></body></html>'
                )
            elif sc == "discovered_bad_then_good":
                self.wfile.write(
                    b'<html><body>'
                    b'<a href="/bad_2026_sdn.csv">Old Sanctions List 2026</a>'
                    b'<a href="/good_2026_sdn.csv">Consolidated Sanctions List 2026</a>'
                    b'</body></html>'
                )
            else:
                self.wfile.write(b"<html><body>Landing</body></html>")
            return

        if self.path == "/sub-downloads":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                b'<html><body><a href="/moved_sdn_2026.csv">SDN Consolidated List 2026</a></body></html>'
            )
            return

        if self.path == "/primary.csv":
            if sc in ("primary_404_mirror_ok", "moved_on_subpage", "discovered_bad_then_good", "all_fail"):
                self.send_response(404)
                self.end_headers()
                return
            if sc == "off_domain_redirect":
                self.send_response(302)
                self.send_header("Location", "https://evil.example.com/sdn.csv")
                self.end_headers()
                return

        if self.path == "/mirror.csv":
            if sc == "primary_404_mirror_ok":
                self.send_response(200)
                self.send_header("Content-Type", "text/csv")
                self.end_headers()
                self.wfile.write(VALID_CSV)
                return
            self.send_response(404)
            self.end_headers()
            return

        if self.path == "/moved_sdn_2026.csv" and sc == "moved_on_subpage":
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.end_headers()
            self.wfile.write(VALID_CSV)
            return

        if self.path == "/bad_2026_sdn.csv":
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.end_headers()
            self.wfile.write(BAD_CSV)
            return

        if self.path == "/good_2026_sdn.csv":
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.end_headers()
            self.wfile.write(VALID_CSV)
            return

        if self.path == "/admin_valid.csv":
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.end_headers()
            self.wfile.write(VALID_CSV)
            return

        if self.path == "/admin_invalid.csv":
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.end_headers()
            self.wfile.write(BAD_CSV)
            return

        self.send_response(404)
        self.end_headers()


class TestPartARoutesAndDiscovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _RouteFixtureHandler)
        cls.port = cls.server.server_port
        cls.host = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.old_env = os.environ.get("CC_SOURCES_STATE_FILE")
        os.environ["CC_SOURCES_STATE_FILE"] = str(Path(self.tmp_dir) / "sources_state.json")
        self.db_path = Path(self.tmp_dir) / "screening.db"
        self.orig_get_file = sm_mod.get_source_file_path
        sm_mod.get_source_file_path = lambda sid: Path(self.tmp_dir) / f"{sid}.csv"

        # Patch logger db connection to use temp sqlite DB
        self.patcher_db = patch("modules.reporting.logger.get_db_connection", side_effect=lambda: sqlite3.connect(self.db_path))
        self.patcher_db.start()

        _RouteFixtureHandler.requests_log = []
        self.sm = SourceManager()
        self.sm.state = {}
        self.sm.registry["test_route_src"] = {
            "id": "test_route_src",
            "authority": "Test Authority",
            "landing_page": f"{self.host}/landing",
            "allowed_domains": ["127.0.0.1"],
            "discovery_keywords": ["sdn", "consolidated", "sanctions"],
            "routes": [
                {"role": "primary", "url": f"{self.host}/primary.csv"},
                {"role": "mirror", "url": f"{self.host}/mirror.csv"},
            ],
            "candidate_urls": [f"{self.host}/primary.csv", f"{self.host}/mirror.csv"],
            "expected": {
                "format": "csv",
                "min_bytes": 50,
                "required_columns": ["id", "name", "type"],
                "min_records": 5,
                "count_range_ratio": [0.5, 2.0],
            },
            "max_age_days": 7,
        }

    def tearDown(self):
        self.patcher_db.stop()
        sm_mod.get_source_file_path = self.orig_get_file
        if self.old_env is None:
            os.environ.pop("CC_SOURCES_STATE_FILE", None)
        else:
            os.environ["CC_SOURCES_STATE_FILE"] = self.old_env
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_primary_404_uses_mirror_and_records_route(self):
        _RouteFixtureHandler.scenario = "primary_404_mirror_ok"
        state, msg = self.sm.refresh_source("test_route_src")
        self.assertIn(state, (STATE_OK, STATE_ADDRESS_CHANGED))
        st = self.sm.state["test_route_src"]
        self.assertEqual(st.get("route_role"), "mirror")
        self.assertEqual(st.get("route_used"), f"{self.host}/mirror.csv")
        self.assertIn("mirror", msg.lower())

    def test_02_moved_file_discovered_and_learned_for_next_refresh(self):
        _RouteFixtureHandler.scenario = "moved_on_subpage"
        state, msg = self.sm.refresh_source("test_route_src")
        self.assertIn(state, (STATE_ADDRESS_CHANGED, STATE_OK))
        st = self.sm.state["test_route_src"]
        expected_moved = f"{self.host}/moved_sdn_2026.csv"
        self.assertEqual(st.get("learned_url"), expected_moved)
        self.assertIn("found automatically", msg)

        # Verify FILE_MOVED event in source_events
        conn = sqlite3.connect(self.db_path)
        rows = conn.execute("SELECT event, message FROM source_events WHERE source='test_route_src'").fetchall()
        conn.close()
        self.assertTrue(any(ev == "FILE_MOVED" and "file moved:" in m for ev, m in rows))

        # Next refresh tries learned URL first (before /primary.csv)
        _RouteFixtureHandler.requests_log = []
        state2, _ = self.sm.refresh_source("test_route_src")
        self.assertIn(state2, (STATE_ADDRESS_CHANGED, STATE_OK))
        self.assertEqual(_RouteFixtureHandler.requests_log[1], "/moved_sdn_2026.csv")

    def test_03_off_domain_redirect_refused(self):
        _RouteFixtureHandler.scenario = "off_domain_redirect"
        self.sm.registry["test_route_src"]["routes"] = [{"role": "primary", "url": f"{self.host}/primary.csv"}]
        self.sm.registry["test_route_src"]["candidate_urls"] = [f"{self.host}/primary.csv"]
        state, msg = self.sm.refresh_source("test_route_src")
        self.assertNotEqual(state, STATE_OK)
        self.assertTrue("rejected" in msg.lower() or "domain" in msg.lower())

    def test_04_all_routes_fail_keeps_copy_and_shows_routes_tried(self):
        # Seed a good copy older than max_age_days
        target = sm_mod.get_source_file_path("test_route_src")
        target.write_bytes(VALID_CSV)
        old_ts = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
        self.sm.state["test_route_src"] = {
            "id": "test_route_src",
            "state": STATE_OK,
            "last_verified_at": old_ts,
            "record_count": 24,
            "sha256": "abc",
            "publication_date": "2026-12-01",
        }
        save_sources_state(self.sm.state)

        _RouteFixtureHandler.scenario = "all_fail"
        state, msg = self.sm.refresh_source("test_route_src")
        self.assertEqual(state, STATE_STALE)
        self.assertTrue(target.is_file())
        self.assertIn("No working route: administrator review needed", msg)
        self.assertTrue(len(self.sm.state["test_route_src"].get("routes_tried", [])) >= 2)

    def test_05_discovered_candidate_fails_validation_tries_next(self):
        _RouteFixtureHandler.scenario = "discovered_bad_then_good"
        state, _ = self.sm.refresh_source("test_route_src")
        self.assertIn(state, (STATE_ADDRESS_CHANGED, STATE_OK))
        self.assertEqual(self.sm.state["test_route_src"].get("route_used"), f"{self.host}/good_2026_sdn.csv")

    def test_06_admin_route_validation_and_non_admin_rejection(self):
        ok_na, msg_na = self.sm.add_admin_route(
            "test_route_src", f"{self.host}/admin_valid.csv", "Mirror", "std_user", is_admin=False
        )
        self.assertFalse(ok_na)
        self.assertIn("Administrator", msg_na)

        ok_bad, msg_bad = self.sm.add_admin_route(
            "test_route_src", f"{self.host}/admin_invalid.csv", "Broken mirror", "admin_user", is_admin=True
        )
        self.assertFalse(ok_bad)
        self.assertIn("validation", msg_bad.lower())

        ok_good, _ = self.sm.add_admin_route(
            "test_route_src", f"{self.host}/admin_valid.csv", "Approved mirror", "admin_user", is_admin=True
        )
        self.assertTrue(ok_good)

    def test_07_mutation_disable_domain_allowlist_must_fail(self):
        # Mutation: bypassing check_domain_allowed would allow evil.example.com
        with patch.object(sm_mod, "check_domain_allowed", return_value=True):
            # When mutated, a disallowed URL is NOT rejected by check_domain_allowed
            self.assertTrue(sm_mod.check_domain_allowed("https://evil.example.com/sdn.csv", ["127.0.0.1"]))
        # Real check_domain_allowed MUST reject it
        self.assertFalse(sm_mod.check_domain_allowed("https://evil.example.com/sdn.csv", ["127.0.0.1"]))


if __name__ == "__main__":
    unittest.main()
