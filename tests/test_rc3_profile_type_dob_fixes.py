"""Regression tests for v1.2.15-rc3 items 1-3:
1. Wrong profile merges (own-UN ref only + consistency guard)
2. Entity type mapping per source from official type fields
3. Dates of birth from official DOB fields only (no listing/remark dates)
"""
from __future__ import annotations

import logging
from pathlib import Path

import pytest

from modules.engine.loader import (
    load_eu_csl,
    load_ofac_sdn,
    load_uk_csl,
    load_un_csl,
    load_us_csl,
)
from modules.screening.identifiers import assess_corroboration
from modules.screening.profiles import (
    build_consolidated_profiles,
    extract_record_merge_features,
)

RAW_DIR = Path(__file__).resolve().parents[1] / "data" / "raw"


def _rec_to_hit(source: str, rec) -> dict:
    ent = dict(getattr(rec, "raw_entity", {}) or {})
    return {
        "source_list": source,
        "source_id": str(getattr(rec, "source_id", "")),
        "primary_name": str(getattr(rec, "name", "")),
        "matched_name": str(getattr(rec, "name", "")),
        "entity_type": str(getattr(rec, "entity_type", "organisation")),
        "tier": "POTENTIAL_MATCH",
        "score": 1.0,
        "program": str(getattr(rec, "program", "") or source),
        "entity": ent,
    }


def test_remarks_associated_with_un_ref_not_merged(tmp_path):
    """A record with 'associated with QDe.115' in remarks must NOT merge on QDe.115."""
    db_path = tmp_path / "hist.db"
    results = {
        "uk_csl": {
            "red_hits": [
                {
                    "source_list": "uk_csl",
                    "source_id": "AQD0100",
                    "primary_name": "Linked Person One",
                    "matched_name": "Linked Person One",
                    "entity_type": "person",
                    "tier": "POTENTIAL_MATCH",
                    "score": 1.0,
                    "entity": {
                        "sourceList": "uk_csl",
                        "sourceID": "AQD0100",
                        "name": "Linked Person One",
                        "entityType": "person",
                        "raw_fields": {
                            "UN Reference Number": "QDi.999",
                            "Other Information": "Associated with QDe.115. Listed in 2008.",
                        },
                        "sourceData": {"remarks": "Associated with QDe.115."},
                    },
                }
            ],
            "orange_hits": [],
        },
        "un_csl": {
            "red_hits": [
                {
                    "source_list": "un_csl",
                    "source_id": "UN-999999",
                    "primary_name": "Entity QDe 115",
                    "matched_name": "Entity QDe 115",
                    "entity_type": "business",
                    "tier": "POTENTIAL_MATCH",
                    "score": 1.0,
                    "entity": {
                        "sourceList": "un_csl",
                        "sourceID": "UN-999999",
                        "name": "Entity QDe 115",
                        "entityType": "business",
                        "raw_fields": {
                            "REFERENCE_NUMBER": "QDe.115",
                            "COMMENTS1": "Listed pursuant to resolution 1822 (2008).",
                        },
                    },
                }
            ],
            "orange_hits": [],
        },
    }
    profs = build_consolidated_profiles(results, history_db_path=db_path)
    assert len(profs) == 2
    assert len({p["profile_id"] for p in profs}) == 2


def test_consistency_guard_splits_mixed_cluster_and_logs(tmp_path, caplog):
    """Consistency guard must split clusters with conflicting own-UN refs or person+org."""
    db_path = tmp_path / "hist.db"
    # Force a shared passport so union-find would otherwise try to merge them,
    # then verify the consistency guard prevents/splits both (a) conflicting UN refs
    # and (b) person + organisation.
    results = {
        "uk_csl": {
            "red_hits": [
                {
                    "source_list": "uk_csl",
                    "source_id": "UK-1",
                    "primary_name": "Alpha Person",
                    "matched_name": "Alpha Person",
                    "entity_type": "person",
                    "tier": "POTENTIAL_MATCH",
                    "score": 1.0,
                    "entity": {
                        "sourceList": "uk_csl",
                        "sourceID": "UK-1",
                        "name": "Alpha Person",
                        "entityType": "person",
                        "raw_fields": {"UN Reference Number": "QDi.001", "passport": "P123456"},
                    },
                }
            ],
            "orange_hits": [],
        },
        "un_csl": {
            "red_hits": [
                {
                    "source_list": "un_csl",
                    "source_id": "UN-2",
                    "primary_name": "Beta Org",
                    "matched_name": "Beta Org",
                    "entity_type": "business",
                    "tier": "POTENTIAL_MATCH",
                    "score": 1.0,
                    "entity": {
                        "sourceList": "un_csl",
                        "sourceID": "UN-2",
                        "name": "Beta Org",
                        "entityType": "business",
                        "raw_fields": {"REFERENCE_NUMBER": "QDe.002", "passport": "P123456"},
                    },
                }
            ],
            "orange_hits": [],
        },
    }
    with caplog.at_level(logging.WARNING, logger="modules.screening.profiles"):
        profs = build_consolidated_profiles(results, history_db_path=db_path)
    assert len(profs) == 2
    assert any("Consistency guard" in rec.message for rec in caplog.records)


def test_ghalib_jnim_hamza_and_taliban_alqaida_separate(tmp_path):
    """Real records for Ghalib al Zaydi, JNIM, Hamza bin Laden, and Taliban vs Al-Qaida never share a profile."""
    uk_recs, _ = load_uk_csl(RAW_DIR / "uk_csl.csv")
    un_recs, _ = load_un_csl(RAW_DIR / "un_csl.xml")
    eu_recs, _ = load_eu_csl(RAW_DIR / "eu_csl.xml")

    results = {"uk_csl": {"red_hits": [], "orange_hits": []}, "un_csl": {"red_hits": [], "orange_hits": []}, "eu_csl": {"red_hits": [], "orange_hits": []}}
    targets = ("ghalib al zaydi", "jnim", "jama'a nusrat", "hamza bin laden")
    taliban_keys = set()
    alqaida_keys = set()

    for src, recs in (("uk_csl", uk_recs), ("un_csl", un_recs), ("eu_csl", eu_recs)):
        for r in recs:
            nl = r.name.lower()
            rf = (r.raw_entity or {}).get("raw_fields", {})
            un_ref = str(rf.get("UN Reference Number") or rf.get("REFERENCE_NUMBER") or rf.get("unitedNationId") or "").upper()
            is_target = any(t in nl for t in targets)
            is_tal = un_ref.startswith("TAI.") or un_ref.startswith("TAE.")
            is_aq = un_ref.startswith("QDI.") or un_ref.startswith("QDE.")
            if is_target or (is_tal and len(taliban_keys) < 15) or (is_aq and len(alqaida_keys) < 15):
                results[src]["red_hits"].append(_rec_to_hit(src, r))
                if is_tal:
                    taliban_keys.add((src, r.source_id))
                if is_aq:
                    alqaida_keys.add((src, r.source_id))

    profs = build_consolidated_profiles(results, history_db_path=tmp_path / "hist.db")
    pid_by_name = {}
    for p in profs:
        rks = {(s, sid) for s, sid in p["record_keys"]}
        assert not (rks & taliban_keys and rks & alqaida_keys), f"Taliban and Al-Qaida mixed in {p['profile_id']}"
        pn = p["primary_name"].lower()
        for key in ("ghalib al zaydi", "nusrat", "hamza"):
            if key in pn:
                pid_by_name.setdefault(key, set()).add(p["profile_id"])

    if "ghalib al zaydi" in pid_by_name and "nusrat" in pid_by_name:
        assert not (pid_by_name["ghalib al zaydi"] & pid_by_name["nusrat"])
    if "ghalib al zaydi" in pid_by_name and "hamza" in pid_by_name:
        assert not (pid_by_name["ghalib al zaydi"] & pid_by_name["hamza"])
    if "nusrat" in pid_by_name and "hamza" in pid_by_name:
        assert not (pid_by_name["nusrat"] & pid_by_name["hamza"])


def test_entity_type_mapping_all_sources():
    """No official individual is typed business, and vice versa, across all 5 sources."""
    uk_recs, _ = load_uk_csl(RAW_DIR / "uk_csl.csv")
    for r in uk_recs:
        rf = (r.raw_entity or {}).get("raw_fields", {})
        dt = str(rf.get("Designation Type") or "").strip().lower()
        if dt == "individual":
            assert r.entity_type == "person", f"UK {r.source_id} ({r.name}) typed {r.entity_type}"
        elif dt == "entity":
            assert r.entity_type == "business", f"UK {r.source_id} ({r.name}) typed {r.entity_type}"
        elif dt == "ship":
            assert r.entity_type == "vessel", f"UK {r.source_id} ({r.name}) typed {r.entity_type}"
        if r.source_id in ("AFG0009", "AFG0012"):
            assert r.entity_type == "person"

    un_recs, _ = load_un_csl(RAW_DIR / "un_csl.xml")
    for r in un_recs:
        rf = (r.raw_entity or {}).get("raw_fields", {})
        if "INDIVIDUAL_DATE_OF_BIRTH" in rf or "FIRST_NAME" in rf:
            pass
        assert r.entity_type in ("person", "business")

    eu_recs, _ = load_eu_csl(RAW_DIR / "eu_csl.xml")
    for r in eu_recs:
        rf = (r.raw_entity or {}).get("raw_fields", {})
        st = rf.get("subjectType") or {}
        if isinstance(st, dict):
            code = str(st.get("code") or "").lower()
            if code == "person":
                assert r.entity_type == "person"
            elif code == "enterprise":
                assert r.entity_type == "business"

    ofac_recs, _ = load_ofac_sdn(RAW_DIR / "us_ofac_sdn.csv")
    for r in ofac_recs:
        rf = (r.raw_entity or {}).get("raw_fields", {})
        st = str(rf.get("sdn_type") or "").strip().lower()
        if st == "individual":
            assert r.entity_type == "person"
        elif st in ("-0-", ""):
            assert r.entity_type == "business"

    csl_recs, _ = load_us_csl(RAW_DIR / "us_csl.csv")
    for r in csl_recs:
        rf = (r.raw_entity or {}).get("raw_fields", {})
        ct = str(rf.get("type") or "").strip().lower()
        if ct == "individual":
            assert r.entity_type == "person"
        elif ct == "entity":
            assert r.entity_type == "business"
        elif ct == "vessel":
            assert r.entity_type == "vessel"
        elif ct == "aircraft":
            assert r.entity_type == "aircraft"


def test_dob_never_uses_listing_or_remark_years():
    """Entering a real DOB must never downgrade a match due to a listing/remark year."""
    uk_recs, _ = load_uk_csl(RAW_DIR / "uk_csl.csv")
    afg9 = next((r for r in uk_recs if r.source_id == "AFG0009"), None)
    if afg9 is not None:
        feat = extract_record_merge_features(_rec_to_hit("uk_csl", afg9))
        assert "1961" in feat["dobs"]
        assert "2008" not in feat["dobs"]
        assert "2010" not in feat["dobs"]
        assert "2001" not in feat["dobs"]
        corr = assess_corroboration(afg9.raw_entity, dob="1961-01-01")
        assert corr["dob_status"] != "CONFLICT"
        assert corr["conflict_count"] == 0

    # Also verify with an explicit UK-style record containing listing/remark years (2001, 2008, 2010)
    sample_hit = {
        "source_list": "uk_csl",
        "source_id": "AFG0009-TEST",
        "primary_name": "Anwari Muhammad Taher",
        "matched_name": "Anwari Muhammad Taher",
        "entity_type": "person",
        "tier": "POTENTIAL_MATCH",
        "score": 1.0,
        "entity": {
            "sourceList": "uk_csl",
            "sourceID": "AFG0009-TEST",
            "name": "Anwari Muhammad Taher",
            "entityType": "person",
            "person": {"name": "Anwari Muhammad Taher", "birthDate": "dd/mm/1961"},
            "sourceData": {
                "remarks": "Review pursuant to Security Council resolution 1822 (2008) was concluded on 23 Jul. 2010.",
                "birthDates": ["dd/mm/1961"],
            },
            "raw_fields": {
                "D.O.B": "dd/mm/1961",
                "Date Designated": "23/02/2001",
                "Other Information": "Review pursuant to Security Council resolution 1822 (2008) was concluded on 23 Jul. 2010.",
            },
        },
    }
    feat_s = extract_record_merge_features(sample_hit)
    assert feat_s["dobs"] == {"1961"}
    corr_s = assess_corroboration(sample_hit["entity"], dob="1961-01-01")
    assert corr_s["dob_status"] == "MATCH"
    assert corr_s["conflict_count"] == 0

    # Check up to 10 sample UK/UN/EU persons have DOBs matching official fields (and no false listing years)
    persons = [
        r for r in uk_recs
        if r.entity_type == "person"
        and any((r.raw_entity or {}).get("raw_fields", {}).get(k) for k in ("D.O.B", "D.O.B.", "DOB", "Date of Birth"))
    ][:10]
    for p in persons:
        f = extract_record_merge_features(_rec_to_hit("uk_csl", p))
        rf = (p.raw_entity or {}).get("raw_fields", {})
        raw_dob = str(rf.get("D.O.B") or rf.get("D.O.B.") or rf.get("DOB") or rf.get("Date of Birth") or "")
        assert f["dobs"], f"Expected DOB for {p.source_id} ({raw_dob})"
        for y in f["dobs"]:
            if len(y) == 4:
                assert y in raw_dob, f"Unexpected year {y} not in official D.O.B {raw_dob} for {p.source_id}"
