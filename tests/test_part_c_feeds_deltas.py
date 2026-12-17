"""Tests for capability register, official feeds, deltas, and conditional checks."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

import modules.common.feeds_and_deltas as fd
import modules.common.source_manager as sm_mod
from modules.common.source_manager import SourceManager


class _FeedHandler(BaseHTTPRequestHandler):
    etag = '"v1"'
    feed_date = "2026-12-16"

    def log_message(self, format, *args):
        return

    def do_GET(self):
        if self.path == "/feed.xml":
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml")
            self.end_headers()
            rss = (
                f'<?xml version="1.0"?><rss><channel>'
                f'<item><title>Sanctions Committee Adds Entry</title>'
                f'<pubDate>{_FeedHandler.feed_date}</pubDate>'
                f'<link>http://127.0.0.1:{self.server.server_port}/notice</link></item>'
                f'</channel></rss>'
            )
            self.wfile.write(rss.encode("utf-8"))
            return

        if self.path == "/data.csv":
            if self.headers.get("If-None-Match") == _FeedHandler.etag:
                self.send_response(304)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.send_header("ETag", _FeedHandler.etag)
            self.end_headers()
            lines = ["ent_num,SDN_Name,SDN_Type,Program"] + [
                f"{i},Org {i},Entity,SDGT" for i in range(1, 15)
            ]
            self.wfile.write(("\n".join(lines) + "\n").encode("utf-8"))
            return

        if self.path == "/api_fail":
            self.send_response(503)
            self.end_headers()
            return

        self.send_response(404)
        self.end_headers()


class TestPartCFeedsAndDeltas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _FeedHandler)
        cls.host = f"http://127.0.0.1:{cls.server.server_port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp())
        self.db_path = self.tmp_dir / "screening.db"
        self.old_env = os.environ.get("CC_SOURCES_STATE_FILE")
        os.environ["CC_SOURCES_STATE_FILE"] = str(self.tmp_dir / "sources_state.json")
        self.patcher_db = patch(
            "modules.reporting.logger.get_db_connection",
            side_effect=lambda: sqlite3.connect(self.db_path),
        )
        self.patcher_db.start()

    def tearDown(self):
        self.patcher_db.stop()
        if self.old_env is None:
            os.environ.pop("CC_SOURCES_STATE_FILE", None)
        else:
            os.environ["CC_SOURCES_STATE_FILE"] = self.old_env
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_capability_register_complete_and_unconfirmed_not_used(self):
        caps = fd.load_source_capabilities()
        required_sources = [
            "us_ofac", "us_csl", "uk_csl", "eu_csl", "un_csl",
            "in_mha_first_schedule", "in_mha_fourth_schedule", "in_mha_unlawful_assoc",
            "gazette_of_india", "bis_aircraft", "eu_air_safety_list", "faa_iasa", "fatf_jurisdictions",
        ]
        for sid in required_sources:
            self.assertIn(sid, caps, f"Missing {sid} in source_capabilities.yaml")
            for k in ("api", "delta", "checksum", "alert_feed", "change_detection"):
                self.assertIn("doc_url", caps[sid][k])
                self.assertIn("status", caps[sid][k])

        # eu_csl alert_feed is unconfirmed -> must NOT trigger
        trig, _, _, _ = fd.poll_confirmed_alert_feed("eu_csl", caps["eu_csl"], "2026-01-01", ["europa.eu"])
        self.assertFalse(trig)

    def test_02_no_retired_ofac_rss_or_third_party_feeds(self):
        cap_text = fd.get_capabilities_path().read_text(encoding="utf-8").lower()
        src_text = Path("config/sources.yaml").read_text(encoding="utf-8").lower()
        for forbidden in ("treasury.gov/ofac/downloads/ofac.rss", "rss.xml?ofac", "opensanctions"):
            self.assertNotIn(forbidden, cap_text)
            self.assertNotIn(forbidden, src_text)
        # Ensure us_ofac alert_feed status is 'none' (retired RSS not used)
        caps = fd.load_source_capabilities()
        self.assertEqual(caps["us_ofac"]["alert_feed"]["status"], "none")
        self.assertEqual(caps["us_ofac"]["alert_feed"]["url"], "")

    def test_03_silent_feed_with_changed_page_flagged(self):
        flagged, msg = fd.check_feed_health("uk_csl", "2026-10-01", "2026-12-15", silence_threshold_days=30)
        self.assertTrue(flagged)
        self.assertIn("feed may be retired or broken: review", msg)

    def test_04_api_route_first_falls_back_on_missing_key_or_failure(self):
        orig_get_file = sm_mod.get_source_file_path
        sm_mod.get_source_file_path = lambda sid: self.tmp_dir / f"{sid}.csv"
        try:
            sm = SourceManager()
            sm.state = {}
            sm.registry["api_test"] = {
                "id": "api_test",
                "allowed_domains": ["127.0.0.1"],
                "routes": [
                    {"role": "api", "url": f"{self.host}/api_fail"},
                    {"role": "primary", "url": f"{self.host}/data.csv"},
                ],
                "candidate_urls": [f"{self.host}/api_fail", f"{self.host}/data.csv"],
                "expected": {"format": "csv", "min_bytes": 50, "required_columns": ["ent_num", "SDN_Name"], "min_records": 5},
            }
            state, _ = sm.refresh_source("api_test")
            self.assertIn(state, ("OK", "ADDRESS_CHANGED"))
            self.assertEqual(sm.state["api_test"]["route_used"], f"{self.host}/data.csv")
        finally:
            sm_mod.get_source_file_path = orig_get_file

    def test_05_ofac_delta_sequence_and_missing_delta_forces_full_download(self):
        base = self.tmp_dir / "base.csv"
        base.write_text("ent_num,SDN_Name,SDN_Type,Program\n1,Alpha,Entity,SDGT\n2,Beta,Entity,SDGT\n", encoding="utf-8")
        out = self.tmp_dir / "out.csv"

        d1 = "action,ent_num,SDN_Name,SDN_Type,Program\nADD,3,Gamma,Entity,SDGT\nREMOVE,2,,\n"
        ok, _, seq = fd.apply_ofac_delta_sequence(base, [(10, d1)], last_seq=9, out_csv_path=out)
        self.assertTrue(ok)
        self.assertEqual(seq, 10)
        txt = out.read_text(encoding="utf-8")
        self.assertIn("Gamma", txt)
        self.assertNotIn("Beta", txt)

        # Gap (last_seq=9, got seq=11) -> forces full download
        ok_gap, msg_gap, _ = fd.apply_ofac_delta_sequence(base, [(11, d1)], last_seq=9, out_csv_path=out)
        self.assertFalse(ok_gap)
        self.assertIn("full download required", msg_gap.lower())

    def test_06_self_computed_delta_across_formats(self):
        prev = self.tmp_dir / "prev.csv"
        nxt = self.tmp_dir / "nxt.csv"
        prev.write_text("Unique ID,Name 6\n1,Alpha\n2,Beta\n3,Gamma\n", encoding="utf-8")
        nxt.write_text("Unique ID,Name 6\n1,Alpha Amended\n3,Gamma\n4,Delta\n", encoding="utf-8")
        spec = {"expected": {"format": "csv", "required_columns": ["Unique ID", "Name 6"]}}
        res = fd.compute_source_delta("uk_csl", prev, nxt, spec, label_name="UK list")
        self.assertEqual(res["added"], 1)
        self.assertEqual(res["removed"], 1)
        self.assertEqual(res["changed"], 1)
        self.assertIn("UK list: +1 added, 1 removed, 1 amended", res["summary"])

    def test_07_alert_item_triggers_only_newer_and_ignores_old(self):
        cap = {
            "alert_feed": {
                "status": "confirmed",
                "url": f"{self.host}/feed.xml",
                "filter_keywords": ["sanctions committee"],
            }
        }
        _FeedHandler.feed_date = "2026-12-16"
        trig_new, d_new, _, _ = fd.poll_confirmed_alert_feed("un_csl", cap, "2026-12-10", ["127.0.0.1"])
        self.assertTrue(trig_new)
        self.assertEqual(d_new, "2026-12-16")

        trig_old, _, _, _ = fd.poll_confirmed_alert_feed("un_csl", cap, "2026-12-16", ["127.0.0.1"])
        self.assertFalse(trig_old)

    def test_08_unchanged_304_not_redownloaded(self):
        unchanged, meta = fd.conditional_check_unchanged(
            f"{self.host}/data.csv", ["127.0.0.1"], prev_etag='"v1"'
        )
        self.assertTrue(unchanged)
        self.assertEqual(meta["etag"], '"v1"')

    def test_09_disallowed_domain_request_refused(self):
        with self.assertRaises(ValueError):
            fd.conditional_check_unchanged("https://evil.example.com/feed.xml", ["127.0.0.1"])


if __name__ == "__main__":
    unittest.main()
