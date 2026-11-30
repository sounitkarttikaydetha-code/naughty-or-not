"""
Tests for T14 Section 4: Real publication / last-updated dates (never hardcoded 2026-10-18 or download time).
"""
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from modules.common.source_manager import extract_publication_date, SourceManager


def test_extract_known_publication_dates(tmp_path):
    uk_file = tmp_path / "uk_csl.csv"
    uk_file.write_text("Report Date: 26-Nov-2026\nUnique ID,Name 6\nRUS0001,Test\n", encoding="utf-8")
    d_uk, lbl_uk = extract_publication_date("uk_csl", uk_file)
    assert d_uk == "2026-11-26"
    assert "FCDO" in lbl_uk

    eu_file = tmp_path / "eu_csl.xml"
    eu_file.write_text('<?xml version="1.0"?><export generationDate="2026-11-27T01:00:00"></export>', encoding="utf-8")
    d_eu, lbl_eu = extract_publication_date("eu_csl", eu_file)
    assert d_eu == "2026-11-27"
    assert "DG FISMA" in lbl_eu

    un_file = tmp_path / "un_csl.xml"
    un_file.write_text('<?xml version="1.0"?><CONSOLIDATED_LIST dateGenerated="2026-11-29T00:00:00Z"></CONSOLIDATED_LIST>', encoding="utf-8")
    d_un, lbl_un = extract_publication_date("un_csl", un_file)
    assert d_un == "2026-11-29"
    assert "UNSC" in lbl_un


def test_download_time_never_used_as_publication_date(tmp_path):
    # File with no publisher date in content and no HTTP Last-Modified header
    csv_file = tmp_path / "us_ofac.csv"
    csv_file.write_text("ent_num,SDN_Name\n1,Test\n", encoding="utf-8")
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    d, lbl = extract_publication_date("us_ofac", csv_file, http_last_modified=None)
    assert d == "Not stated by publisher"
    assert d != today_str
    assert lbl == "Not stated by publisher"

    # With HTTP Last-Modified header, uses header and labels it as such
    d_hdr, lbl_hdr = extract_publication_date("us_ofac", csv_file, http_last_modified="Mon, 23 Nov 2026 12:00:00 GMT")
    assert d_hdr == "2026-11-23"
    assert "Last-Modified" in lbl_hdr


def test_legacy_seed_2026_10_18_overwritten_by_real_content_date(tmp_path):
    uk_file = tmp_path / "uk_csl.csv"
    uk_file.write_text("Report Date: 26-Nov-2026\nUnique ID,Name 6\nRUS0001,Test\n", encoding="utf-8")
    sm = SourceManager()
    sm.state["uk_csl"] = {"id": "uk_csl", "publication_date": "2026-10-18", "state": "OK"}
    with patch("modules.common.source_manager.get_source_file_path", return_value=uk_file):
        st = sm.get_source_state("uk_csl")
    assert st["publication_date"] == "2026-11-26"
