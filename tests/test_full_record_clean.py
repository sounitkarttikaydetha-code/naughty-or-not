"""
Tests for T14 Section 2: Structured full records with zero raw HTML, zero technical dumps,
and parsed OFAC remark facts.
"""
import pytest

from modules.common.records_store import (
    build_structured_record_sections,
    parse_remark_facts,
    get_record,
)


def test_parse_ofac_remark_facts():
    rem = (
        "DOB 01 Jan 1970; POB Damascus, Syria; nationality Syria; "
        "citizen Syria; Passport A123456 (Syria); Gender Male; a.k.a. AL-ASSAD, Hafez."
    )
    facts = parse_remark_facts(rem)
    assert any("01 Jan 1970" in d for d in facts["dob"])
    assert any("Damascus" in p for p in facts["pob"])
    assert any("Syria" in n for n in facts["nationality"])
    assert any("Syria" in c for c in facts["citizenship"])
    assert any("A123456" in doc for doc in facts["id_docs"])
    assert any("Male" in g for g in facts["gender"])
    assert any("AL-ASSAD" in a for a in facts["aliases"])


def test_structured_sections_no_html_or_technical_dumps():
    sample_records = [
        ("us_ofac", {"name": "DOE, John", "entityType": "person", "sourceID": "1001", "sourceData": {"remarks": "DOB 1975; POB Cairo, Egypt; nationality Egypt", "program": ["SDGT"]}, "raw_fields": {"sdn_name": "DOE, John"}}),
        ("us_ofac", {"name": "ACME CORP", "entityType": "business", "sourceID": "1002", "sourceData": {"program": ["RUSSIA-EO14024"]}, "addresses": ["123 Main St"]}),
        ("us_csl", {"name": "SIBERIAN AIRLINES", "entityType": "business", "sourceID": "csl-1", "raw_fields": {"programs": ["DPL"], "start_date": "2022-04-07"}}),
        ("us_csl", {"name": "IVANOV, Ivan", "entityType": "person", "sourceID": "csl-2", "raw_fields": {"dates_of_birth": "1980-05-05"}}),
        ("uk_csl", {"name": "ALPHA LLC", "entityType": "business", "sourceID": "RUS0001", "raw_fields": {"Regime Name": "Russia", "Date Designated": "2022-03-15"}}),
        ("uk_csl", {"name": "PETROV, Petr", "entityType": "person", "sourceID": "RUS0002", "raw_fields": {"UK Statement of Reasons": "Sanctioned individual"}}),
        ("eu_csl", {"name": "BETA BANK", "entityType": "business", "sourceID": "EU.1", "raw_fields": {"regulation": "269/2014"}}),
        ("eu_csl", {"name": "SIDOROV, S", "entityType": "person", "sourceID": "EU.2", "raw_fields": {"Town of birth": "Moscow"}}),
        ("un_csl", {"name": "GAMMA GROUP", "entityType": "business", "sourceID": "UN-1", "raw_fields": {"LISTED_ON": "2020-01-01"}}),
        ("un_csl", {"name": "KHAN, Ali", "entityType": "person", "sourceID": "UN-2", "raw_fields": {"COMMENTS1": "Senior operative"}}),
    ]
    for src_id, rec in sample_records:
        secs = build_structured_record_sections(rec, source_id=src_id, copy_date="2026-11-30")
        assert "Identity" in secs
        flat = "\n".join(f"{sec}: {lbl}={val}" for sec, items in secs.items() for lbl, val in items)
        for forbidden in ("<div", "class=", "====", "</div>"):
            assert forbidden not in flat, f"Forbidden markup '{forbidden}' in {src_id}: {flat}"
        # Friendly source name instead of raw internal ID
        assert src_id not in flat
        # Verify OFAC remark facts landed in Date and place of birth / Nationality
        if rec.get("sourceID") == "1001":
            assert "Date and place of birth" in secs
            assert "Nationality and citizenship" in secs
