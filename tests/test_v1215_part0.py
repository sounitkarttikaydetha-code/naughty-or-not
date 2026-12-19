"""Tests for v1.2.15 Part 0 fixes (0.1 PDF reliability & Country export, 0.5 matching fixes)."""

from pathlib import Path
import time

import pypdf

from modules.common.reasons import translate_reason
from modules.india.client import IndiaClient
from modules.reporting.generator import _atomic_write_file, generate_reports
from modules.screening.tiering import (
    TIER_BELOW_THRESHOLD,
    TIER_NO_MATCH,
    TIER_POSSIBLE_MATCH,
    TIER_POTENTIAL_MATCH,
    _is_adjacent_transposition,
    screen_query_all_lists,
    tier_india_results,
    tier_single_entity,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _overall_tier(res: dict) -> str:
    ranks = {
        TIER_POTENTIAL_MATCH: 3,
        TIER_POSSIBLE_MATCH: 2,
        TIER_BELOW_THRESHOLD: 1,
        TIER_NO_MATCH: 0,
    }
    best = TIER_NO_MATCH
    for data in res.values():
        t = (data.get("best_hit") or {}).get("tier") or TIER_NO_MATCH
        if ranks.get(t, 0) > ranks.get(best, 0):
            best = t
    return best


def test_01_atomic_write_file_preserves_target_on_failure(tmp_path: Path):
    target = tmp_path / "sample.pdf"
    target.write_bytes(b"original-bytes")

    def _failing_writer(p: Path) -> None:
        p.write_bytes(b"partial-corrupt")
        raise RuntimeError("disk full")

    try:
        _atomic_write_file(target, _failing_writer)
        raise AssertionError("Expected RuntimeError")
    except RuntimeError:
        pass

    assert target.read_bytes() == b"original-bytes"
    assert list(tmp_path.glob("*.tmp")) == []


def test_01_country_pdf_and_excel_generation_under_10s(tmp_path: Path, monkeypatch):
    from modules.reporting import generator as gen

    monkeypatch.setattr(gen, "get_reports_dir", lambda: tmp_path)
    t0 = time.perf_counter()
    pdf_path, xlsx_path = generate_reports(
        search_type="Country",
        inputs={
            "query": "Iran",
            "country_details": {
                "country": "Iran",
                "tier": "RED",
                "fatf_status": "Black List (Call for Action)",
                "fatf_date": "2026-10-23",
                "programs": ["IRGC", "IRAN", "IFSR"],
                "hit_counts": {"us_ofac": 420, "uk_csl": 180, "eu_csl": 150, "un_csl": 45},
                "export_control": {"summary": "EAR Country Group E:1 / E:2"},
            },
        },
        overall_banner="HIGH RISK — FATF Black List & Comprehensive Sanctions",
        source_statuses=[
            {"source": "FATF High-Risk Jurisdictions", "status": "OK", "date": "2026-10-23"},
            {"source": "US OFAC SDN", "status": "OK", "date": "2026-12-01"},
        ],
        country_risk_hits=[
            {"source": "FATF", "status": "Black List", "details": "Call for Action"},
        ],
    )
    elapsed = time.perf_counter() - t0

    assert elapsed < 10.0, f"Country PDF/Excel generation too slow: {elapsed:.2f}s"
    assert pdf_path.is_file() and pdf_path.stat().st_size > 1000
    assert xlsx_path.is_file() and xlsx_path.stat().st_size > 1000

    reader = pypdf.PdfReader(str(pdf_path))
    assert len(reader.pages) >= 1
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Iran" in text
    assert "Country Sanctions Regimes" in text


def test_01_ui_download_buttons_prevent_rerun_and_have_fallback():
    import py_compile
    for rel in ("app/app.py", "modules/ownership/ui.py"):
        py_compile.compile(str(PROJECT_ROOT / rel), doraise=True)
        src = (PROJECT_ROOT / rel).read_text(encoding="utf-8")
        assert 'st.download_button(' in src
        count_btns = src.count("st.download_button(")
        count_ignore = src.count('on_click="ignore"')
        assert count_ignore >= count_btns, (
            f"{rel}: expected on_click='ignore' on every st.download_button ({count_ignore} < {count_btns})"
        )
        assert "Preparing report" in src
    app_src = (PROJECT_ROOT / "app/app.py").read_text(encoding="utf-8")
    own_src = (PROJECT_ROOT / "modules/ownership/ui.py").read_text(encoding="utf-8")
    assert "Copy details for IT" in app_src
    assert "Copy details for support" in own_src


def test_05_vessel_exact_match_returns_likely_type_differs():
    vessel_entity = {
        "name": "SOLO ES MEJOR",
        "primary_name": "SOLO ES MEJOR",
        "matched_name": "SOLO ES MEJOR",
        "match": 0.8123,
        "entityType": "vessel",
        "sourceList": "us_ofac",
        "sourceID": "58370",
        "vessel": {"name": "SOLO ES MEJOR"},
        "sourceData": {"sdnType": "vessel", "Programs": "RUSSIA-EO14024"},
    }
    res = tier_single_entity("SOLO ES MEJOR", vessel_entity, query_type="organisation")
    assert res is not None
    assert res["tier"] == TIER_POTENTIAL_MATCH
    assert res["reason"] == "vessel_type_differs"
    assert "not the type of party" in translate_reason(res["reason"]).lower()

    partial_vessel = dict(vessel_entity, name="SOLO ES MEJOR DOS", primary_name="SOLO ES MEJOR DOS", matched_name="SOLO ES MEJOR DOS", match=0.76)
    res_partial = tier_single_entity("SOLO ES MEJOR", partial_vessel, query_type="organisation")
    assert res_partial is not None
    assert res_partial["tier"] == TIER_POSSIBLE_MATCH
    assert res_partial["reason"] == "type_mismatch"


def test_05_adjacent_transpositions_and_missed_org_variants():
    assert _is_adjacent_transposition("ronseft", "rosneft")
    assert _is_adjacent_transposition("hizblalah", "hizballah")
    assert not _is_adjacent_transposition("sberbank", "sberbanc")

    cases = [
        ("Ronseft", "ROSNEFT OIL COMPANY", "ROSNEFT", 0.6641, "us_ofac", "17022"),
        ("VTB aBnk", "VTB BANK", "VTB BANK", 0.7852, "uk_csl", "RUS0250"),
        ("Air Iran", "IRAN AIR", "IRAN AIR", 0.8123, "us_ofac", "25237"),
        ("Hizblalah", "HIZBALLAH", "HIZBALLAH", 0.7105, "us_ofac", "4697"),
        ("Al-Qaia", "AL-QAIDA", "AL-QAIDA", 0.7581, "uk_csl", "AQD0027"),
        ("Hivkision", "HANGZHOU HIKVISION DIGITAL TECHNOLOGY CO., LTD.", "HIKVISION", 0.6700, "us_csl", "30946"),
        (
            "Korrea Mining Development Trading Corporation",
            "KOREA MINING DEVELOPMENT TRADING CORPORATION",
            "KOREA MINING DEVELOPMENT TRADING CORPORATION",
            0.8007,
            "us_ofac",
            "9345",
        ),
    ]
    for query, prim, alias, score, src, sid in cases:
        ent = {
            "name": prim,
            "primary_name": prim,
            "matched_name": alias,
            "match": score,
            "entityType": "business",
            "sourceList": src,
            "sourceID": sid,
            "business": {"name": prim, "altNames": [alias] if alias != prim else []},
        }
        tiered = tier_single_entity(query, ent, query_type="organisation")
        assert tiered is not None, f"{query} dropped to None"
        assert tiered["tier"] in (TIER_POTENTIAL_MATCH, TIER_POSSIBLE_MATCH), f"{query} gave {tiered['tier']} ({tiered['reason']})"


def test_05_person_transliteration_and_camel_case_capped_at_possible():
    targets = {
        "usmanov": {
            "name": "USMANOV Alisher Burkhanovich",
            "match": 0.7513,
            "entityType": "person",
            "sourceList": "uk_csl",
            "sourceID": "RUS0266",
            "person": {"name": "USMANOV Alisher Burkhanovich", "altNames": []},
        },
        "lavrov": {
            "name": "LAVROV, Sergei Viktorovich",
            "match": 0.7513,
            "entityType": "person",
            "sourceList": "us_ofac",
            "sourceID": "35233",
            "person": {"name": "LAVROV, Sergei Viktorovich", "altNames": []},
        },
        "sechin": {
            "name": "SECHIN, Igor Ivanovich",
            "match": 0.7635,
            "entityType": "person",
            "sourceList": "us_ofac",
            "sourceID": "16692",
            "person": {"name": "SECHIN, Igor Ivanovich", "altNames": []},
        },
        "yevgeny prigozhin": {
            "name": "Prigozhin Yevgeniy Viktorovich",
            "match": 0.8123,
            "entityType": "person",
            "sourceList": "uk_csl",
            "sourceID": "LIB0071",
            "person": {"name": "Prigozhin Yevgeniy Viktorovich", "altNames": []},
        },
    }

    class _MockClient:
        def search(self, name: str, type=None, min_match: float = 0.50, source=None, limit: int = 50, **kwargs):
            key = (name or "").strip().lower()
            ent = targets.get(key)
            if ent and (source is None or ent["sourceList"] == source):
                return {"status": "ok", "query": name, "results": {"entities": [dict(ent)]}}
            return {"status": "ok", "query": name, "results": {"entities": []}}

    mock_client = _MockClient()
    for q in ("Usmanoff", "Lavroff", "Setchin", "YevgenyPrigozhin"):
        res = screen_query_all_lists(q, client=mock_client, query_type="person")
        tier = _overall_tier(res)
        assert tier == TIER_POSSIBLE_MATCH, f"{q} gave {tier}, expected {TIER_POSSIBLE_MATCH}"


def test_05_india_mha_transposition_fixes():
    ic = IndiaClient()
    pfi_raw = ic.screen("Popular rFont of India", search_type="ORGANISATION")
    assert any(m.get("id") == "IN-UAPA-ASSOC-13-PFI" for m in pfi_raw.get("matches", []))
    pfi_tiered = tier_india_results("Popular rFont of India", pfi_raw, query_type="organisation")
    assert pfi_tiered["tier"] == TIER_POSSIBLE_MATCH

    maz_raw = ic.screen("Masood zAhar", search_type="PERSON")
    assert any(m.get("id") == "IN-UAPA-IND-1" for m in maz_raw.get("matches", []))
    maz_tiered = tier_india_results("Masood zAhar", maz_raw, query_type="person")
    assert maz_tiered["tier"] == TIER_POSSIBLE_MATCH


def test_05_clean_indian_sector_word_company_stays_below_possible():
    res = screen_query_all_lists("Malabar Cargo Pvt Ltd", query_type="organisation")
    assert _overall_tier(res) in (TIER_BELOW_THRESHOLD, TIER_NO_MATCH)

    emirates_alloys = {
        "name": "Emirates Alloys",
        "primary_name": "Emirates Alloys",
        "matched_name": "Emirates Alloys",
        "match": 0.7600,
        "entityType": "business",
        "sourceList": "us_csl",
        "sourceID": "348beda00b6c7ffa36dbf4314152dd5bfe83e0616f955ac8f3f2379e",
        "business": {"name": "Emirates Alloys", "altNames": []},
    }
    res_em = tier_single_entity("Emirates", emirates_alloys, query_type="organisation")
    assert res_em is not None
    assert res_em["tier"] == TIER_POSSIBLE_MATCH
