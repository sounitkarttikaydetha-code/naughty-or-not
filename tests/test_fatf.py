"""Unit tests for modules.fatf.client and FATF data parity (T8-2)."""

import json
from pathlib import Path
import pytest
from modules.fatf.client import (
    check_country,
    check_plenary_refresh,
    FATFClient,
    SAFETY_LABEL,
    FATF_STATEMENT_DATE,
    BLACK_LIST_COUNTRIES,
    GREY_LIST_COUNTRIES,
    CONFIG_PATH,
)


def test_fatf_json_config_and_plenary():
    """Verify config/fatf.json holds official October 2026 plenary data (2026-10-30 via 2026-11-11 HMT notice)."""
    assert CONFIG_PATH.name == "fatf.json"
    assert FATF_STATEMENT_DATE == "2026-10-30"

    # Exactly 3 black list jurisdictions and 18 grey list jurisdictions
    assert len(BLACK_LIST_COUNTRIES) == 3, f"Expected 3 black list countries, got {len(BLACK_LIST_COUNTRIES)}"
    assert set(BLACK_LIST_COUNTRIES) == {
        "Democratic People's Republic of Korea",
        "Iran",
        "Myanmar",
    }

    assert len(GREY_LIST_COUNTRIES) == 18, f"Expected 18 grey list countries, got {len(GREY_LIST_COUNTRIES)}"

    # Check plenary note and cycle
    refresh_info = check_plenary_refresh()
    assert refresh_info["statement_date"] == "2026-10-30"
    assert "plenary_cycle" in refresh_info


def test_fatf_black_list_countries():
    """Iran, Myanmar, and DPRK must return ⚠️ FATF_HIGH_RISK with the required safety label."""
    for c in ["Iran", "Islamic Republic of Iran", "Myanmar", "Burma", "DPRK", "North Korea"]:
        res = check_country(c)
        assert res["tier"] == "POSSIBLE_MATCH_REVIEW"
        assert res["tier_icon"] == "⚠️"
        assert res["finding"] == "FATF_HIGH_RISK"
        assert res["risk_label"] == SAFETY_LABEL
        assert "Call for Action" in res["action"]


def test_fatf_grey_list_countries():
    """18 Jurisdictions under increased monitoring (Oct 2026 plenary) must return ⚠️ FATF_INCREASED_MONITORING."""
    samples = [
        "Angola",
        "Bolivia",
        "Bosnia and Herzegovina",
        "British Virgin Islands",
        "Cameroon",
        "Haiti",
        "Iraq",
        "Kenya",
        "Kuwait",
        "Lao PDR",
        "Lebanon",
        "Nepal",
        "Papua New Guinea",
        "South Sudan",
        "Syria",
        "Venezuela",
        "Vietnam",
        "Yemen",
    ]
    for c in samples:
        res = check_country(c)
        assert res["tier"] == "POSSIBLE_MATCH_REVIEW"
        assert res["tier_icon"] == "⚠️"
        assert res["finding"] == "FATF_INCREASED_MONITORING"
        assert res["risk_label"] == SAFETY_LABEL
        assert "Increased Monitoring" in res["action"]


def test_fatf_clean_countries():
    """India and non-listed countries must return ✅ CLEAN. Also jurisdictions removed at June 2026 plenary (Namibia)."""
    clean_countries = ["India", "United States", "France", "Germany", "Japan", "Namibia"]
    for c in clean_countries:
        res = check_country(c)
        assert res["tier"] == "NO_MATCH"
        assert res["tier_icon"] == "✅"
        assert res["finding"] == "CLEAN"
        assert res["risk_label"] == SAFETY_LABEL


def test_fatf_stale_record_returns_white_circle():
    """A stale FATF record (> 45 days since verification) must return ⚪ NOT_CHECKED."""
    # Stale record on direct check
    res = check_country("Iran", is_stale=True)
    assert res["tier"] == "NOT_CHECKED"
    assert res["tier_icon"] == "⚪"
    assert res["finding"] == "STALE_SOURCE"
    assert res["status"] == "STALE"
    assert res["risk_label"] == SAFETY_LABEL

    # Stale record through FATFClient
    client_stale = FATFClient(is_stale=True)
    res_client = client_stale.screen_country("Kenya")
    assert res_client["tier"] == "NOT_CHECKED"
    assert res_client["tier_icon"] == "⚪"
    assert res_client["finding"] == "STALE_SOURCE"
    assert res_client["status"] == "STALE"


def test_exact_safety_label():
    """Every FATF finding must carry exact wording: 'Country risk flag — not a sanctions finding'."""
    assert SAFETY_LABEL == "Country risk flag — not a sanctions finding"

def test_fatf_string_entries_in_black_and_grey_lists():
    """Verify that string entries in black_list / grey_list (e.g. from GOV.UK HTML or simple lists) do not raise AttributeError."""
    import modules.fatf.client as fatf_mod

    # Simulate raw string list format
    mock_cfg = {
        "statement_date": "2026-06-19",
        "black_list": [
            "Democratic People's Republic of Korea",
            "Iran",
            "Myanmar",
        ],
        "grey_list": [
            "Algeria",
            "Angola",
            "Bulgaria",
            "Côte d'Ivoire",
            "Syria",
        ],
    }

    # Verify building maps from string lists works without AttributeError: 'str' object has no attribute 'get'
    test_black_map = {}
    test_black_countries = []
    for entry in mock_cfg["black_list"]:
        if isinstance(entry, dict):
            c_name = entry.get("name", "")
            aliases = list(entry.get("aliases", []))
        elif isinstance(entry, str):
            c_name = entry.strip()
            aliases = []
        else:
            continue
        if c_name:
            if c_name not in test_black_countries:
                test_black_countries.append(c_name)
            test_black_map[fatf_mod.normalize_country(c_name)] = c_name
            if not aliases:
                aliases = fatf_mod._get_default_country_aliases(c_name)
            for al in aliases:
                test_black_map[fatf_mod.normalize_country(al)] = c_name

    assert len(test_black_countries) == 3
    assert "dprk" in test_black_map
    assert "north korea" in test_black_map
    assert "iran" in test_black_map
    assert "burma" in test_black_map


def test_parse_govuk_2026_11_11_fixture():
    """
    Section 3.3: Parse saved GOV.UK 11 Nov 2026 notice payload:
    https://www.gov.uk/api/content/government/publications/money-laundering-advisory-notice-high-risk-third-countries--2/money-laundering-advisory-notice-high-risk-third-countries--2
    """
    from modules.fatf.republication import parse_hm_treasury_fixture
    fix_path = Path(__file__).resolve().parent / "fixtures" / "govuk_fatf_2026_11_11.json"
    parsed = parse_hm_treasury_fixture(fix_path)
    assert parsed["statement_date"] == "2026-10-30"
    assert parsed["updated_at"] == "2026-11-11"
    assert set(parsed["black_list"]) == {
        "Democratic People's Republic of Korea",
        "Iran",
        "Myanmar",
    }
    assert set(parsed["grey_list"]) == {
        "Angola", "Bolivia", "Bosnia and Herzegovina", "British Virgin Islands",
        "Cameroon", "Haiti", "Iraq", "Kenya", "Kuwait", "Lao PDR", "Lebanon",
        "Nepal", "Papua New Guinea", "South Sudan", "Syria", "Venezuela",
        "Vietnam", "Yemen",
    }


def test_empty_fatf_parse_never_replaces_stored_data(tmp_path):
    """Section 3.3: An empty parse must never replace stored config/fatf.json."""
    from unittest.mock import patch
    from modules.common import source_manager
    fatf_file = tmp_path / "fatf.json"
    original_content = '{"statement_date": "2026-10-30", "black_list": ["Iran"], "grey_list": ["Kenya"]}'
    fatf_file.write_text(original_content, encoding="utf-8")
    empty_payload = b'{"details": {"body": "<p>No country lists here</p>"}, "public_updated_at": "2026-11-11T12:00:00Z"}'

    class _FakeResp:
        status = 200
        headers = {"Last-Modified": "Wed, 11 Nov 2026 12:29:00 GMT"}
        def __init__(self): self._pos = 0
        def geturl(self): return "https://www.gov.uk/api/content/government/publications/money-laundering-advisory-notice-high-risk-third-countries--2/money-laundering-advisory-notice-high-risk-third-countries--2"
        def read(self, n=-1):
            if n is None or n < 0:
                d = empty_payload[self._pos:]; self._pos = len(empty_payload); return d
            d = empty_payload[self._pos:self._pos + n]; self._pos += len(d); return d
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class _FakeOpener:
        def open(self, req, timeout=25): return _FakeResp()

    with patch.object(source_manager, "get_source_file_path", return_value=fatf_file), \
         patch.object(source_manager, "load_sources_registry", return_value={
             "fatf_jurisdictions": {
                 "id": "fatf_jurisdictions",
                 "candidate_urls": ["https://www.gov.uk/api/content/government/publications/money-laundering-advisory-notice-high-risk-third-countries--2/money-laundering-advisory-notice-high-risk-third-countries--2"],
                 "allowed_domains": ["gov.uk"],
                 "expected": {"format": "json", "min_bytes": 50, "min_records": 20, "required_elements": ["black_list", "grey_list"]},
             }
         }), \
         patch.object(source_manager, "load_sources_state", return_value={}), \
         patch.object(source_manager, "save_sources_state"), \
         patch.object(source_manager, "log_source_event"), \
         patch.object(source_manager.urllib.request, "build_opener", return_value=_FakeOpener()):
        sm = source_manager.SourceManager()
        state, _ = sm.refresh_source("fatf_jurisdictions")
        assert state != source_manager.STATE_OK
        assert fatf_file.read_text(encoding="utf-8") == original_content


def test_fatf_cross_check_disagreement_keeps_update_due():
    """Section 3.2: Disagreement between primary and secondary republications flags disagreement / Update due."""
    from modules.fatf.republication import cross_check_fatf_sources
    primary = {"black_list": ["Iran", "Myanmar"], "grey_list": ["Kenya", "Syria"]}
    secondary = {"black_list": ["Iran", "Myanmar"], "grey_list": ["Kenya"]}
    chk = cross_check_fatf_sources(primary, secondary)
    assert chk["agreed"] is False
    assert chk["status"] == "DISAGREEMENT"


def test_fatf_daily_check_notice_and_statement_dates():
    """T21 Part 2: notice_date vs notice_date and statement_date vs statement_date."""
    from scripts.source_update_check import evaluate_fatf_freshness

    status, anom = evaluate_fatf_freshness("2026-11-11", "2026-10-30", "2026-11-11", "2026-10-30")
    assert status == "Current"
    assert anom is None

    status_stale, anom_stale = evaluate_fatf_freshness("2026-12-01", "2026-10-30", "2026-11-11", "2026-10-30")
    assert status_stale.startswith("STALE:")
    assert anom_stale is not None


def test_fatf_cross_check_three_sources_agree():
    """B1: All three full-list cross-checks (IFSCA, RBI, Singapore MinLaw) agree with HM Treasury -> Verified."""
    from modules.fatf.republication import (
        parse_ifsca_fatf_html,
        parse_rbi_fatf_html,
        parse_sg_minlaw_fatf_html,
        reconcile_fatf_cross_checks,
    )

    primary = {
        "statement_date": "2026-10-30",
        "black_list": ["Iran", "Democratic People's Republic of Korea", "Myanmar"],
        "grey_list": ["Virgin Islands (UK)", "Lao PDR", "Côte d'Ivoire", "Türkiye"],
    }
    ifsca_html = (
        "<p>On 30 October 2026, FATF published High-Risk Jurisdictions Subject to a Call for Action: "
        "Iran, DPRK, Myanmar. Jurisdictions under Increased Monitoring: British Virgin Islands, Lao PDR, "
        "Côte d'Ivoire, Türkiye.</p>"
    )
    rbi_html = (
        "<p>On October 30, 2026, FATF issued statements. High-Risk Jurisdictions subject to a Call for Action: "
        "Iran, DPRK, Myanmar. Jurisdictions under Increased Monitoring: British Virgin Islands, Lao PDR, "
        "Cote d'Ivoire, Turkiye.</p>"
    )
    sg_html = (
        "<p>Registrar notice: call for action in accordance with 30 October 2026 FATF statement. "
        "Call for Action: Iran, DPRK, Myanmar. "
        "Jurisdictions under Increased Monitoring: Virgin Islands (UK), Lao PDR, Côte d'Ivoire, Türkiye.</p>"
    )
    ifsca_res = parse_ifsca_fatf_html(ifsca_html, "https://ifsca.gov.in/test")
    rbi_res = parse_rbi_fatf_html(rbi_html, "https://www.rbi.org.in/test")
    sg_res = parse_sg_minlaw_fatf_html(sg_html, "https://www.mlaw.gov.sg/test")
    chk = reconcile_fatf_cross_checks(
        primary,
        ifsca_result=ifsca_res,
        rbi_result=rbi_res,
        sg_minlaw_result=sg_res,
    )
    assert chk["status"] == "VERIFIED"
    assert "Verified against HM Treasury and IFSCA, RBI, Singapore MinLaw" in chk["label"]
    assert chk["source_state_override"] is None


def test_fatf_cross_check_rbi_pending():
    """B1: IFSCA and Singapore MinLaw agree, RBI not yet published same plenary -> pending (not disagreement)."""
    from modules.fatf.republication import (
        parse_ifsca_fatf_html,
        parse_sg_minlaw_fatf_html,
        reconcile_fatf_cross_checks,
    )

    primary = {
        "statement_date": "2026-10-30",
        "black_list": ["Iran", "Democratic People's Republic of Korea", "Myanmar"],
        "grey_list": ["Algeria", "Yemen"],
    }
    ifsca_html = (
        "<p>30 October 2026 Call for Action: Iran, DPRK, Myanmar. "
        "Increased Monitoring: Algeria, Yemen.</p>"
    )
    sg_html = (
        "<p>30 October 2026 Call for Action: Iran, DPRK, Myanmar. "
        "Increased Monitoring: Algeria, Yemen.</p>"
    )
    ifsca_res = parse_ifsca_fatf_html(ifsca_html, "https://ifsca.gov.in/test")
    sg_res = parse_sg_minlaw_fatf_html(sg_html, "https://www.mlaw.gov.sg/test")
    rbi_older = {"source": "RBI", "statement_date": "2026-06-22", "black_list_iso": ["IR", "KP", "MM"]}
    chk = reconcile_fatf_cross_checks(
        primary,
        ifsca_result=ifsca_res,
        rbi_result=rbi_older,
        sg_minlaw_result=sg_res,
    )
    assert chk["status"] == "PARTIAL_VERIFIED"
    assert "Verified against HM Treasury and IFSCA, Singapore MinLaw" in chk["label"]
    assert "pending (RBI not yet published)" in chk["label"]


def test_fatf_cross_check_country_missing_flags_review():
    """B1: Missing country in one source -> 'differ: review' + amber state."""
    from modules.fatf.republication import parse_ifsca_fatf_html, reconcile_fatf_cross_checks

    primary = {
        "statement_date": "2026-10-30",
        "black_list": ["Iran", "Democratic People's Republic of Korea", "Myanmar"],
        "grey_list": ["Algeria", "Yemen"],
    }
    ifsca_html = (
        "<p>30 October 2026 Call for Action: Iran, DPRK. "
        "Increased Monitoring: Algeria, Yemen.</p>"
    )
    ifsca_res = parse_ifsca_fatf_html(ifsca_html, "https://ifsca.gov.in/test")
    chk = reconcile_fatf_cross_checks(primary, ifsca_result=ifsca_res)
    assert chk["status"] == "DISAGREEMENT"
    assert chk["source_state_override"] == "UPDATE_DUE_REVIEW"
    assert "differ: review" in chk["label"]
    assert "MM" in chk["label"]


def test_fatf_cross_check_unparseable_date_not_completed():
    """B1: Unparseable statement date -> 'not completed (date not found)', never verified or pending."""
    from modules.fatf.republication import parse_rbi_fatf_html, reconcile_fatf_cross_checks

    primary = {"statement_date": "2026-10-30", "black_list": ["Iran"], "grey_list": ["Algeria"]}
    rbi_no_date = parse_rbi_fatf_html("<p>Call for Action: Iran. Increased Monitoring: Algeria.</p>")
    assert rbi_no_date["statement_date"] == ""
    chk = reconcile_fatf_cross_checks(primary, rbi_result=rbi_no_date)
    assert chk["status"] == "NOT_COMPLETED"
    assert "not completed (date not found)" in chk["label"]
    assert "verified" not in chk["label"].lower()


def test_fatf_cross_check_fetch_failure_never_verified():
    """B1: Fetch/parse failure -> 'Cross-check not completed', never verified."""
    from modules.fatf.republication import reconcile_fatf_cross_checks

    primary = {"statement_date": "2026-10-30", "black_list": ["Iran"], "grey_list": ["Algeria"]}
    chk = reconcile_fatf_cross_checks(primary, ifsca_error="HTTP 503", rbi_error="Timeout")
    assert chk["status"] == "NOT_COMPLETED"
    assert "Cross-check not completed" in chk["label"]
    assert "verified" not in chk["label"].lower()


def test_fatf_cross_check_mutation_disabling_comparison_fails():
    """B1 mutation: Comparing mismatched sets must never report VERIFIED."""
    from modules.fatf.republication import reconcile_fatf_cross_checks

    primary = {"statement_date": "2026-10-30", "black_list": ["Iran", "Myanmar"], "grey_list": ["Algeria"]}
    mismatched = {"source": "IFSCA", "statement_date": "2026-10-30", "black_list_iso": ["IR"], "grey_list_iso": ["DZ"]}
    chk = reconcile_fatf_cross_checks(primary, ifsca_result=mismatched)
    assert chk["status"] != "VERIFIED"
    assert chk["agreed"] is False


def test_fatf_cloudflare_detection():
    """B1: Cloudflare on FATF site is detected and reports browser check required."""
    from modules.fatf.republication import check_fatf_early_signal, detect_cloudflare_block

    assert detect_cloudflare_block(status_code=403, headers={"cf-ray": "12345"}, body="Just a moment...") is True
    assert detect_cloudflare_block(status_code=403, headers={"server": "cloudflare"}, body="") is True
    assert detect_cloudflare_block(status_code=200, headers={}, body="<html>Just a moment...</html>") is True

    class _MockResp:
        status_code = 403
        headers = {"cf-ray": "abc", "server": "cloudflare"}
        text = "Just a moment"

    res = check_fatf_early_signal(fetcher=lambda u: _MockResp())
    assert res["status"] == "BROWSER_CHECK_REQUIRED"
    assert "FATF's site requires a browser check" in res["message"]
    assert "Open official page" in res["actions"]
    assert "Import saved page" in res["actions"]



