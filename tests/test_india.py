"""Unit tests for modules.india.client and modules.india.parser."""

import pytest
from pathlib import Path
from modules.india.client import IndiaClient
from modules.india.parser import (
    parse_first_schedule,
    parse_fourth_schedule,
    parse_unlawful_associations,
)


@pytest.fixture(scope="module")
def india_client():
    return IndiaClient()


def test_the_resistance_front_with_parent(india_client):
    """'The Resistance Front' must return 🔴 POTENTIAL_MATCH with parent Lashkar-E-Taiba."""
    res = india_client.screen("The Resistance Front")
    assert res["tier_icon"] == "🔴"
    assert res["tier"] == "POTENTIAL_MATCH"
    assert res["top_match"] is not None
    assert res["parent_organization"] == "Lashkar-E-Taiba"
    assert "First Schedule" in res["schedule"]


def test_hafiz_saeed_individual(india_client):
    """'Hafiz Saeed' must return 🔴 POTENTIAL_MATCH with MHA official serial number #2."""
    res = india_client.screen("Hafiz Saeed")
    assert res["tier_icon"] == "🔴"
    assert res["tier"] == "POTENTIAL_MATCH"
    assert res["top_match"] is not None
    assert res["top_match"]["authority_id"] == "2"
    assert "Fourth Schedule" in res["schedule"]
    assert any("Hafiz Saeed" in (m["matched_name"] or "") for m in res["matches"])


def test_mha_fourth_schedule_ids(india_client):
    """Verify official MHA serial numbers for 3 other key individuals:
    - Masood Azhar: #1
    - Dawood Ibrahim: #4
    - Mohammed Shaheed Faisal: #80
    """
    res_azhar = india_client.screen("Masood Azhar")
    assert res_azhar["top_match"]["authority_id"] == "1"

    res_dawood = india_client.screen("Dawood Ibrahim")
    assert res_dawood["top_match"]["authority_id"] == "4"

    res_faisal = india_client.screen("Mohammed Shaheed Faisal")
    assert res_faisal["top_match"]["authority_id"] == "80"


def test_revolutionary_peoples_front_with_parent(india_client):
    """'Revolutionary People's Front' must return 🔴 POTENTIAL_MATCH with parent 'Meitei Extremist Organizations'."""
    res = india_client.screen("Revolutionary People's Front")
    assert res["tier_icon"] == "🔴"
    assert res["tier"] == "POTENTIAL_MATCH"
    assert res["top_match"] is not None
    assert res["parent_organization"] == "Meitei Extremist Organizations"
    assert "Unlawful Associations" in res["schedule"]


def test_campus_front_of_india(india_client):
    """'Campus Front of India' must return 🔴 POTENTIAL_MATCH with parent 'Popular Front of India'."""
    res = india_client.screen("Campus Front of India")
    assert res["tier_icon"] == "🔴"
    assert res["tier"] == "POTENTIAL_MATCH"
    assert res["top_match"] is not None
    assert res["parent_organization"] == "Popular Front of India"
    assert "Unlawful Associations" in res["schedule"]


def test_shahzad_bhatti_network(india_client):
    """'Shahzad Bhatti Network' (#46 in First Schedule) must return 🔴 POTENTIAL_MATCH."""
    res = india_client.screen("Shahzad Bhatti Network")
    assert res["tier_icon"] == "🔴"
    assert res["tier"] == "POTENTIAL_MATCH"
    assert res["top_match"] is not None
    assert res["top_match"]["authority_id"] == "46"
    assert "First Schedule" in res["schedule"]


def test_clean_entities_no_match(india_client):
    """Clean commercial entities like 'Jaipur International Airport Limited' and 'Air India' must return ✅ NO_MATCH."""
    res_airport = india_client.screen("Jaipur International Airport Limited")
    assert res_airport["tier_icon"] == "✅"
    assert res_airport["tier"] == "NO_MATCH"
    assert len(res_airport["matches"]) == 0

    res_airline = india_client.screen("Air India")
    assert res_airline["tier_icon"] == "✅"
    assert res_airline["tier"] == "NO_MATCH"
    assert len(res_airline["matches"]) == 0


def test_visibility_of_parse_failure():
    """If a source fails or file is corrupt, client must return ⚪ NOT_CHECKED with Not stated by publisher."""
    non_existent = Path("data/india/does_not_exist.pdf")
    res_fs = parse_first_schedule(non_existent)
    assert res_fs["status"] == "FAILED"
    assert "File not found" in res_fs["error"]
    assert res_fs["last_good_date"] == "Not stated by publisher"

    client = IndiaClient(first_schedule_path=non_existent)
    res_screen = client.screen("Hafiz Saeed")
    assert res_screen["tier_icon"] == "⚪"
    assert res_screen["tier"] == "NOT_CHECKED"
    assert res_screen["finding"] == "SOURCE_UNAVAILABLE"
    assert res_screen["last_good_date"] == "Not stated by publisher"


def test_reconciliation_entity_counts():
    """Verify entity counts (80 individuals, 46 base first schedule)."""
    fs = parse_first_schedule()
    assert fs["status"] == "OK"
    assert len(fs["entities"]) >= 46

    ind = parse_fourth_schedule()
    assert ind["status"] == "OK"
    assert len(ind["entities"]) == 80  # Exactly 80 individuals from MHA Fourth Schedule

    unl = parse_unlawful_associations()
    assert unl["status"] == "OK"
    assert len(unl["entities"]) >= 23  # 23 base rows expanded with sub-groups and fronts


def test_raw_index_india_counts():
    """Verify that raw indexer parses all 44 Section 3 unlawful associations (Finding A-13)."""
    from modules.raw_search.indexer import parse_india_records
    records = parse_india_records()
    ua_records = [r for r in records if r[0] == "in_mha_unlawful_assoc"]
    fs_records = [r for r in records if r[0] == "in_mha_first_schedule"]
    ind_records = [r for r in records if r[0] == "in_mha_fourth_schedule"]
    assert len(ua_records) == 44, f"Expected 44 unlawful associations in raw index, got {len(ua_records)}"
    assert len(fs_records) == 48, f"Expected 48 First Schedule organisations in raw index, got {len(fs_records)}"
    assert len(ind_records) == 80, f"Expected 80 Fourth Schedule individuals in raw index, got {len(ind_records)}"


def test_b1_mha_queries_and_benchmark_integration():
    """Verify B1: all 4 MHA queries hit their MHA list via IndiaClient and run_query_set merge."""
    from scripts.run_query_set import _merge_india_results, _summarize_list_results

    client = IndiaClient()
    cases = [
        ("Students Islamic Movement of India", "ORGANIZATION", "in_mha_first_schedule", "IN-UAPA-ORG-22"),
        ("Popular Front of India", "ORGANIZATION", "in_mha_unlawful_assoc", "IN-UAPA-ASSOC-13-PFI"),
        ("Campus Front of India", "ORGANIZATION", "in_mha_unlawful_assoc", "IN-UAPA-ASSOC-13-Campus_Front_of_India"),
        ("Hafiz Saeed", "INDIVIDUAL", "in_mha_fourth_schedule", "IN-UAPA-IND-2"),
    ]
    seen_sources = set()
    for query, stype, expected_src, expected_id in cases:
        res = client.screen(query, search_type=stype)
        assert res["tier"] == "POTENTIAL_MATCH", f"{query} returned {res['tier']}"
        list_res = {}
        _merge_india_results(list_res, res, query=query, query_type="person" if stype == "INDIVIDUAL" else "organisation")
        assert expected_src in list_res, f"{query} missing {expected_src} in {list(list_res.keys())}"
        overall_tier, top_src, top_id, _, _, _, _, _, all_ids = _summarize_list_results(list_res)
        assert overall_tier in {"LIKELY", "POSSIBLE"}
        assert top_src == expected_src
        assert expected_id in all_ids
        seen_sources.add(top_src)
    assert seen_sources == {"in_mha_first_schedule", "in_mha_fourth_schedule", "in_mha_unlawful_assoc"}


def test_t20_item1_salman_sheikh_not_likely_and_mutation_guard(monkeypatch):
    """T20 Item 1: Salman Sheikh is capped below LIKELY via tiering.py; bypassing tiering fails."""
    from modules.screening import tiering
    from scripts.run_query_set import _merge_india_results, _summarize_list_results

    client = IndiaClient()
    raw_res = client.screen("Salman Sheikh", search_type="INDIVIDUAL")
    assert raw_res["tier"] == "POTENTIAL_MATCH"  # Raw IndiaClient still returns POTENTIAL_MATCH

    tiered = tiering.tier_india_results("Salman Sheikh", raw_res, query_type="person")
    assert tiered["tier"] != tiering.TIER_POTENTIAL_MATCH
    assert tiered["tier"] == tiering.TIER_POSSIBLE_MATCH

    list_res = {}
    _merge_india_results(list_res, raw_res, query="Salman Sheikh", query_type="person")
    overall_tier, _, _, _, _, _, _, _, _ = _summarize_list_results(list_res)
    assert overall_tier != "LIKELY"

    # Mutation check: if tier_single_entity were bypassed (returning raw POTENTIAL_MATCH),
    # Salman Sheikh would wrongly become LIKELY
    def _bypass_tier(query, entity, **kwargs):
        return {
            "tier": tiering.TIER_POTENTIAL_MATCH,
            "reason": "bypassed",
            "score": entity.get("match", 0.0),
            "primary_name": entity.get("name", ""),
            "matched_name": entity.get("name", ""),
            "source_list": entity.get("sourceList", ""),
            "source_id": entity.get("sourceID", ""),
            "program": "",
        }

    monkeypatch.setattr(tiering, "tier_single_entity", _bypass_tier)
    mutated = tiering.tier_india_results("Salman Sheikh", raw_res, query_type="person")
    assert mutated["tier"] == tiering.TIER_POTENTIAL_MATCH, "Mutation check must detect bypassed tiering"


def _sample_routes():
    from modules.india.mha_discovery import _load_gazette_routes_from_yaml
    return _load_gazette_routes_from_yaml()


def test_egazette_newer_notification_raises_update_due():
    """Item 4: Notification dated after copy raises UPDATE_DUE with exact banner text."""
    from modules.india.mha_discovery import run_egazette_tracker

    html = (
        "<table><tr><td>Ministry of Home Affairs</td>"
        "<td>Addition of Terrorist Organisation to First Schedule of UAPA (CG-DL-E-01112026-260001)</td>"
        "<td>2026-11-01</td></tr></table>"
    )
    res = run_egazette_tracker(last_copy_date="2026-10-18", routes_cfg=_sample_routes(), fetcher=lambda u: html)
    assert res["status"] == "UPDATE_DUE"
    assert res["update_due"] is True
    assert "New UAPA notification found (2026-11-01," in res["message"]
    assert "Update lists, and check the official page." in res["message"]


def test_egazette_older_notification_stays_ok():
    """Item 4: Notification older than or equal to copy date does not raise UPDATE_DUE."""
    from modules.india.mha_discovery import run_egazette_tracker

    html = (
        "<table><tr><td>Ministry of Home Affairs</td>"
        "<td>First Schedule of UAPA (CG-DL-E-01102026-258000)</td>"
        "<td>2026-10-01</td></tr></table>"
    )
    res = run_egazette_tracker(last_copy_date="2026-10-18", routes_cfg=_sample_routes(), fetcher=lambda u: html)
    assert res["status"] == "OK"
    assert res["update_due"] is False


def test_egazette_each_fallback_route_in_turn():
    """Item 4: Primary blocked -> each fallback route (2..6) returns the finding with route recorded."""
    from modules.india.mha_discovery import run_egazette_tracker

    routes = _sample_routes()
    for target_idx in range(1, len(routes)):
        target_route = routes[target_idx]
        html = (
            '<a href="/notif/uapa-2026">Designation of terrorist organisation under section 35 of the UAPA '
            'S.O. 5080(E) entry 46 Shahzad Bhatti Network</a> 2026-11-05'
        )

        def _fetch(url, tid=target_route["url"], body=html):
            if url != tid:
                raise ConnectionError("Blocked / timeout")
            return body

        res = run_egazette_tracker(last_copy_date="2026-10-18", routes_cfg=routes, fetcher=_fetch)
        assert res["status"] == "OK", f"Fallback route {target_route['id']} failed"
        assert res["findings"][0]["coverage_label"] == "covered (entity present)"
        assert res["route_used"] == target_route["id"]


def test_egazette_merge_duplicate_notifications_across_routes():
    """Item 4: Same notification reported by two routes merges into one finding showing both sources."""
    from modules.india.mha_discovery import merge_uapa_notifications

    cands = [
        {"so_number": "S.O. 5080(E)", "notification_id": "S.O. 5080(E)", "date": "2026-09-16", "title": "Shahzad Bhatti Network", "entity_name": "Shahzad Bhatti Network", "source_route": "egazette"},
        {"so_number": "S.O. 5080(E)", "notification_id": "S.O. 5080(E)", "date": "2026-09-24", "title": "RBI Circular on S.O. 5080(E)", "entity_name": "", "source_route": "rbi"},
    ]
    merged = merge_uapa_notifications(cands)
    assert len(merged) == 1
    assert set(merged[0]["sources"]) == {"egazette", "rbi"}


def test_egazette_all_routes_fail_returns_not_completed():
    """Item 4: All routes failing -> 'e-Gazette check not completed (tried: ...)', never OK."""
    from modules.india.mha_discovery import run_egazette_tracker

    def _fail(url):
        raise TimeoutError("Connection timed out")

    res = run_egazette_tracker(last_copy_date="2026-10-18", routes_cfg=_sample_routes(), fetcher=_fail)
    assert res["status"] == "NOT_COMPLETED"
    assert res["needs_help"] is True
    assert "e-Gazette check not completed (tried:" in res["message"]
    assert res["status"] != "OK"


def test_egazette_bot_challenge_blocked_never_ok():
    """Item 4: Bot challenge / CAPTCHA page is treated as blocked, never OK."""
    from modules.india.mha_discovery import run_egazette_tracker

    res = run_egazette_tracker(
        last_copy_date="2026-10-18",
        routes_cfg=_sample_routes(),
        fetcher=lambda u: "<html><body>cf-browser-verification Verify you are human</body></html>",
    )
    assert res["status"] == "NOT_COMPLETED"
    assert "e-Gazette check not completed" in res["message"]


def test_egazette_unparseable_page_does_not_crash():
    """Item 4: Malformed/binary/unparseable HTML does not crash and never returns OK."""
    from modules.india.mha_discovery import run_egazette_tracker

    res = run_egazette_tracker(
        last_copy_date="2026-10-18",
        routes_cfg=_sample_routes(),
        fetcher=lambda u: "<<<NOT HTML>>> \x00\x01\x02",
    )
    assert res["status"] in ("NO_NOTIFICATIONS_READ", "NOT_COMPLETED")
    assert res["status"] != "OK"


def test_egazette_parse_success_from_saved_pib_and_rbi_pages():
    """Saved PIB & RBI HTML pages extract known 2026 UAPA notices with dates and titles."""
    from modules.india.mha_discovery import parse_pib_route, parse_rbi_route, run_egazette_tracker

    saved_pib = (
        "<ul>"
        "<li><a title='MHA extends ban on Islamic Research Foundation as an unlawful association under the UAPA' "
        "href='/PressReleseDetail.aspx?PRID=2335757'>MHA extends ban on Islamic Research Foundation...</a>"
        "<span class='publishdatesmall'>Posted on: 13 Nov 2026</span></li>"
        "<li><a title='MHA declares Shahzad Bhatti Network as a terrorist organization under UAPA' "
        "href='/PressReleseDetail.aspx?PRID=2311078'>MHA declares Shahzad Bhatti Network...</a>"
        "<span class='publishdatesmall'>Posted on: 16 Sep 2026</span></li>"
        "</ul>"
    )
    saved_rbi = (
        "<table>"
        "<tr><td class='tableheader'><b>Sep 24, 2026</b></td></tr>"
        "<tr><td><a href='NotificationUser.aspx?Id=13713&Mode=0'>Designation of terrorist organisation under clause (a) of sub-section (1) of section 35 of the Unlawful Activities (Prevention) Act, 1967 and listed in the First Schedule of the Act</a></td></tr>"
        "<tr><td class='tableheader'><b>Jul 15, 2026</b></td></tr>"
        "<tr><td><a href='NotificationUser.aspx?Id=13564&Mode=0'>Designation of 23 individuals under clause (a) of sub-section (1) and sub-section (2) of section 35 of the Unlawful Activities (Prevention) Act, 1967 and listed in the Fourth Schedule of the Act</a></td></tr>"
        "</table>"
    )
    pib_items = parse_pib_route(saved_pib)
    assert len(pib_items) == 2
    assert {i["date"] for i in pib_items} == {"2026-11-13", "2026-09-16"}

    rbi_items = parse_rbi_route(saved_rbi)
    assert len(rbi_items) == 2
    assert {i["date"] for i in rbi_items} == {"2026-09-24", "2026-07-15"}

    res = run_egazette_tracker(
        last_copy_date="2026-10-18",
        routes_cfg=[{"order": 3, "id": "pib", "url": "https://www.pib.gov.in/AllRelease.aspx?reg=3&lang=1", "parse_method": "parse_pib_route"}],
        fetcher=lambda u: saved_pib,
    )
    assert res["status"] == "OK"
    assert res["last_notification_date_seen"] == "2026-11-13"
    assert "Islamic Research Foundation" in res["last_notification_title_seen"]
    assert res["covered_by_mha_copy"] is True
    assert any(f.get("coverage_label") == "covered (extension of existing entry)" for f in res["findings"])


def test_egazette_blocked_page_never_ok():
    """Blocked/CAPTCHA page returns NOT_COMPLETED and never OK."""
    from modules.india.mha_discovery import run_egazette_tracker

    res = run_egazette_tracker(
        last_copy_date="2026-10-18",
        routes_cfg=_sample_routes(),
        fetcher=lambda u: "<html><body>Access Denied - Verify you are human (CAPTCHA)</body></html>",
    )
    assert res["status"] == "NOT_COMPLETED"
    assert res["needs_help"] is True


def test_egazette_parsed_but_nothing_found_never_ok():
    """Reachable page with 0 UAPA notifications returns NO_NOTIFICATIONS_READ, never OK."""
    from modules.india.mha_discovery import run_egazette_tracker

    res = run_egazette_tracker(
        last_copy_date="2026-10-18",
        routes_cfg=_sample_routes(),
        fetcher=lambda u: "<html><body><a href='/news'>Routine press release</a></body></html>",
    )
    assert res["status"] == "NO_NOTIFICATIONS_READ"
    assert "check completed, no notifications could be read (tried:" in res["message"]
    assert res["status"] != "OK"


def test_egazette_offline_all_fail_returns_not_completed():
    """Offline/network errors on all routes return NOT_COMPLETED and never OK."""
    from modules.india.mha_discovery import run_egazette_tracker

    def _offline(url):
        raise OSError("Network is unreachable")

    res = run_egazette_tracker(last_copy_date="2026-10-18", routes_cfg=_sample_routes(), fetcher=_offline)
    assert res["status"] == "NOT_COMPLETED"
    assert "e-Gazette check not completed" in res["message"]


def test_egazette_mutation_disabling_comparison_fails():
    """Item 4 mutation: Comparing a future notification against an older copy must trigger UPDATE_DUE."""
    from modules.india.mha_discovery import run_egazette_tracker

    html = '<a href="/uapa">Section 35 UAPA notification CG-DL-E-15112026-260999</a> 2026-11-15'
    res = run_egazette_tracker(last_copy_date="2026-10-18", routes_cfg=_sample_routes(), fetcher=lambda u: html)
    assert res["update_due"] is True, "Disabling date comparison would fail to flag 2026-11-15 > 2026-10-18"


def test_mha_publication_date_never_download_date():
    """Item 9: MHA publication_date comes from list/notification date or 'Not stated by publisher', never download date."""
    from datetime import datetime, timezone
    from pathlib import Path
    from modules.common.source_manager import extract_publication_date

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    today_http = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
    for sid, fpath in [
        ("in_mha_first_schedule", Path("data/india/first_schedule.pdf")),
        ("in_mha_fourth_schedule", Path("data/india/fourth_schedule.json")),
        ("in_mha_unlawful_assoc", Path("data/india/unlawful_associations.json")),
    ]:
        pub_d, _ = extract_publication_date(sid, fpath, http_last_modified=today_http)
        assert pub_d != today_str, f"{sid} leaked download date {today_str} as publication_date"


def test_mha_get_record_local_lookup():
    """MHA full record lookup resolves in_mha_first_schedule, in_mha_fourth_schedule, and in_mha_unlawful_assoc."""
    from modules.common.records_store import get_record, build_structured_record_sections

    for sid, rid in (
        ("in_mha_fourth_schedule", "IN-UAPA-IND-58"),
        ("in_mha_fourth_schedule", "IN-UAPA-IND-1"),
        ("in_mha_first_schedule", "IN-UAPA-ORG-1"),
        ("in_mha_unlawful_assoc", "IN-UAPA-ASSOC-1"),
    ):
        rec = get_record(sid, rid)
        assert rec is not None, f"Expected local record for {sid}/{rid}"
        sections = build_structured_record_sections(rec, source_id=sid)
        assert "Identity" in sections


def test_a2_irf_extension_shows_covered_extension():
    """A2: IRF extension notice is covered as 'covered (extension of existing entry)' and does not raise UPDATE_DUE."""
    from modules.india.mha_discovery import run_egazette_tracker

    html = (
        "<table><tr><td>Ministry of Home Affairs</td>"
        "<td>Extension of ban on Islamic Research Foundation (IRF) under UAPA (S.O. 5123(E))</td>"
        "<td>2026-11-13</td></tr></table>"
    )
    res = run_egazette_tracker(last_copy_date="2026-10-27", routes_cfg=_sample_routes(), fetcher=lambda u: html)
    assert res["status"] == "OK"
    assert res["update_due"] is False
    assert res["findings"][0]["coverage_label"] == "covered (extension of existing entry)"


def test_a2_invented_organisation_shows_update_due_with_name():
    """A2: New invented organisation not in MHA lists raises UPDATE_DUE and names the missing entity."""
    from modules.india.mha_discovery import run_egazette_tracker

    html = (
        "<table><tr><td>Ministry of Home Affairs</td>"
        "<td>Addition of Zorgon Vanguard Front to First Schedule of UAPA (S.O. 5999(E))</td>"
        "<td>2026-12-12</td></tr></table>"
    )
    res = run_egazette_tracker(last_copy_date="2026-10-27", routes_cfg=_sample_routes(), fetcher=lambda u: html)
    assert res["status"] == "UPDATE_DUE"
    assert res["update_due"] is True
    assert "Zorgon Vanguard Front" in res["message"]
    assert "UPDATE_DUE" in res["findings"][0]["coverage_label"]


def test_a3_confirmed_notification_stays_covered_on_next_run(tmp_path, monkeypatch):
    """A3: confirm_egazette_checked stores the notification so subsequent runs treat it as covered."""
    from modules.common.source_manager import SourceManager

    state_file = tmp_path / "sources_state.json"
    monkeypatch.setattr("modules.common.source_manager.get_sources_state_file", lambda: state_file)
    monkeypatch.setattr("modules.common.source_manager.log_source_event", lambda **kwargs: None)

    html = (
        "<table><tr><td>Ministry of Home Affairs</td>"
        "<td>Addition of Zorgon Vanguard Front to First Schedule of UAPA (S.O. 5999(E))</td>"
        "<td>2026-12-12</td></tr></table>"
    )
    sm = SourceManager()
    res1 = sm.run_egazette_check(routes_cfg=_sample_routes(), fetcher=lambda u: html)
    assert res1["status"] == "UPDATE_DUE"

    sm.confirm_egazette_checked("analyst_alice", "Verified manually")

    sm2 = SourceManager()
    res2 = sm2.run_egazette_check(routes_cfg=_sample_routes(), fetcher=lambda u: html)
    assert res2["status"] == "OK"
    assert res2["update_due"] is False
    assert res2["findings"][0]["coverage_label"] == "confirmed by analyst_alice; entity not found in list"


def test_a1_refreshed_mha_file_shows_new_date(tmp_path):
    """A1: Refreshed MHA HTML file shows its new Updated On date; file without date shows Not stated by publisher."""
    html_dated = (
        '<html><body><span>Updated On: <time datetime="2026-12-01T10:00:00+05:30">01.12.2026</time></span>'
        '<div class="documentRecordTitle">1. Test Individual @ Test Alias</div></body></html>'
    )
    f_dated = tmp_path / "fourth_dated.html"
    f_dated.write_text(html_dated, encoding="utf-8")
    res_dated = parse_fourth_schedule(f_dated, allow_fallback=False)
    assert res_dated["status"] == "OK"
    assert res_dated["publication_date"] == "2026-12-01"
    assert res_dated["last_good_date"] == "2026-12-01"

    html_nodate = '<html><body><div class="documentRecordTitle">1. Test Individual</div></body></html>'
    f_nodate = tmp_path / "fourth_nodate.html"
    f_nodate.write_text(html_nodate, encoding="utf-8")
    res_nodate = parse_fourth_schedule(f_nodate, allow_fallback=False)
    assert res_nodate["status"] == "OK"
    assert res_nodate["publication_date"] == "Not stated by publisher"


def test_a1_no_hardcoded_dates_in_india_parser():
    """A1 static check: no hardcoded YYYY-MM-DD dates remain in modules/india/parser.py."""
    import re
    parser_src = Path("modules/india/parser.py").read_text(encoding="utf-8")
    hardcoded = re.findall(r"\b202\d-\d{2}-\d{2}\b", parser_src)
    assert hardcoded == [], f"Found hardcoded dates in modules/india/parser.py: {hardcoded}"


def test_b2_pib_newer_notice_shows_link_and_date_without_changing_status():
    """B2: PIB notice newer than Gazette shows link and date only, and list status stays OK."""
    from modules.india.mha_discovery import run_egazette_tracker

    egazette_html = (
        "<table><tr><td>Ministry of Home Affairs</td>"
        "<td>First Schedule of UAPA (CG-DL-E-01102026-258000)</td>"
        "<td>2026-10-01</td></tr></table>"
    )
    pib_html = (
        "<ul><li><a title='MHA issues UAPA notification on New Threat Group' "
        "href='/PressReleseDetail.aspx?PRID=2400001'>MHA issues UAPA notification...</a>"
        "<span class='publishdatesmall'>Posted on: 15 Dec 2026</span></li></ul>"
    )

    def _fetch(url: str) -> str:
        if "pib.gov.in" in url:
            return pib_html
        return egazette_html

    routes = [
        {"order": 1, "id": "egazette", "url": "https://egazette.gov.in/", "parse_method": "parse_egazette_route", "notice_role": "authoritative_change_notice"},
        {"order": 3, "id": "pib", "url": "https://www.pib.gov.in/AllRelease.aspx?reg=3&lang=1", "parse_method": "parse_pib_route", "notice_role": "secondary_change_notice"},
    ]
    res = run_egazette_tracker(
        last_copy_date="2026-10-18",
        routes_cfg=routes,
        fetcher=_fetch,
        include_secondary=True,
    )
    assert res["status"] == "OK"
    assert res["update_due"] is False
    assert len(res["secondary_notices"]) == 1
    notice = res["secondary_notices"][0]
    assert notice["date"] == "2026-12-15"
    assert "PRID=2400001" in notice["url"]
    assert "Newer notice found: 2026-12-15," in notice["message"]
    assert "open link to check" in notice["message"]






