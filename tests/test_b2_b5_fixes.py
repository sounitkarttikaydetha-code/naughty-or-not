"""Tests for Part B2 (false-red caps), B3 (edge inputs), B4 (country detail), and B5 (FATF dates)."""

from modules.engine.engine import PythonEngine
from modules.fatf.client import FATF_NOTICE_DATE, FATF_STATEMENT_DATE, check_plenary_refresh
from modules.screening.country import CountryEngine
from modules.screening.tiering import TIER_NO_MATCH, TIER_POSSIBLE_MATCH, TIER_POTENTIAL_MATCH, screen_query_all_lists


def _all_hits_flat(res):
    reds, oranges = [], []
    for src, d in res.items():
        reds.extend(d.get("red_hits") or [])
        oranges.extend(d.get("orange_hits") or [])
    return reds, oranges


def test_b2_false_reds_capped():
    eng = PythonEngine()
    non_red_cases = [
        ("Lotus Logistics Limited", "Organisation"),
        ("Ganga Logistics Pvt Ltd", "Organisation"),
        ("ITC Limited", "Organisation"),
        ("Jio Platforms", "Organisation"),
        ("Safran", "Organisation"),
        ("Abdul Rahman", "Person"),
        ("حماس", "Organisation"),
    ]
    for query, qtype in non_red_cases:
        res = screen_query_all_lists(query, client=eng, query_type=qtype, enable_transliteration=True)
        reds, _ = _all_hits_flat(res)
        assert len(reds) == 0, f"{query} ({qtype}) had unexpected RED hits: {[(h.get('source_id'), h.get('primary_name'), h.get('reason')) for h in reds]}"

    # Wei Zhang: WEI, Zhao (23647) must NOT be red; ZHANG, Wei (45391) is exact primary name
    res_wz = screen_query_all_lists("Wei Zhang", client=eng, query_type="Person", enable_transliteration=True)
    reds_wz, _ = _all_hits_flat(res_wz)
    assert all(str(h.get("source_id")) != "23647" for h in reds_wz), "WEI, Zhao (23647) must not be RED for Wei Zhang"

    # Siberia Airlines & S7: never red via us_ofac SIBERIA (37078)
    for q in ("Siberia Airlines", "S7"):
        res_s = screen_query_all_lists(q, client=eng, query_type="Airline", enable_transliteration=True)
        ofac_reds = res_s["us_ofac"].get("red_hits") or []
        assert all(str(h.get("source_id")) != "37078" for h in ofac_reds), f"{q} must not be RED via us_ofac SIBERIA (37078)"

    # Li Na: stays RED with common-name prompt
    res_ln = screen_query_all_lists("Li Na", client=eng, query_type="Person", enable_transliteration=True)
    reds_ln, _ = _all_hits_flat(res_ln)
    assert len(reds_ln) >= 1
    assert reds_ln[0].get("common_name_prompt") == "Common name: add date of birth or nationality"


def test_b3_edge_inputs():
    eng = PythonEngine()

    # 1-2 char queries rejected unless identifier/alias route
    for short_q in ("a", "ab", "X"):
        res = screen_query_all_lists(short_q, client=eng, query_type="Organisation")
        assert res["us_ofac"].get("rejected") is True
        assert res["us_ofac"]["best_hit"]["tier"] == TIER_NO_MATCH

    # "S7" reaches alias route and is NOT rejected
    res_s7 = screen_query_all_lists("S7", client=eng, query_type="Airline")
    assert not res_s7["us_csl"].get("rejected")
    assert res_s7["us_csl"]["best_hit"]["tier"] == TIER_POTENTIAL_MATCH

    # Single generic words never LIKELY
    for gw in ("Bank", "Ltd", "Air", "International", "Airlines"):
        res_g = screen_query_all_lists(gw, client=eng, query_type="Organisation")
        reds_g, _ = _all_hits_flat(res_g)
        assert len(reds_g) == 0, f"Generic word {gw!r} must never be LIKELY"

    # Non-letter inputs rejected
    for nl_q in ("*", "%", ".."):
        res_nl = screen_query_all_lists(nl_q, client=eng, query_type="Organisation")
        assert res_nl["us_ofac"].get("rejected") is True
        assert res_nl["us_ofac"]["best_hit"]["reason"] == "no_letters"

    # Non-Latin input sets warning and tries transliteration
    res_nonlat = screen_query_all_lists("حماس", client=eng, query_type="Organisation", enable_transliteration=True)
    assert res_nonlat["us_ofac"].get("is_non_latin") is True
    assert res_nonlat["us_ofac"].get("warning")
    assert res_nonlat["us_ofac"].get("transliterated")

    # 200+ char query capped cleanly without crash
    long_q = "A" * 250
    res_long = screen_query_all_lists(long_q, client=eng, query_type="Organisation")
    assert "us_ofac" in res_long


def test_b4_country_detail_and_b5_fatf_dates():
    ceng = CountryEngine()
    cres = ceng.screen_country("Iran")
    regimes_data = cres.get("regimes_data") or {}
    active = [
        k for k in ("us_sanctions", "uk_sanctions", "eu_sanctions", "un_sanctions")
        if str((regimes_data.get(k) or {}).get("type") or "").strip().lower() not in {"", "none"}
    ]
    assert len(active) >= 1
    assert cres.get("fatf_finding") == "FATF_HIGH_RISK"

    assert FATF_STATEMENT_DATE == "2026-10-30"
    assert FATF_NOTICE_DATE == "2026-11-11"
    pl = check_plenary_refresh()
    assert pl["statement_date"] == "2026-10-30"
    assert pl["notice_date"] == "2026-11-11"
