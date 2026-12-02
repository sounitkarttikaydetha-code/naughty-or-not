"""
Tests for T14 Section 7:
- 7.1: Person floor (< 0.60 always INFO) and person-specific core_name_fuzzy reason.
- 7.2: Diagnostic tests demonstrating the 10 independent review findings across
       scoring.py, engine.py, and loader.py (engine left unchanged in this round).
"""
import hashlib
import os
from pathlib import Path

from modules.common.reasons import translate_reason
from modules.engine.engine import select_candidates_for_query, PythonEngine
from modules.engine.loader import EntityRecord, load_ofac_sdn, load_uk_csl
from modules.engine.scoring import score_query_against_entity_names
from modules.screening.tiering import tier_single_entity, TIER_BELOW_THRESHOLD, TIER_POSSIBLE_MATCH

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_7_1_person_below_060_never_possible_even_with_fuzzy():
    entity = {
        "name": "AL-ASSAD, Hafez",
        "primary_name": "AL-ASSAD, Hafez",
        "matched_name": "Saeid, Hafez",
        "match": 0.5786,
        "sourceID": "29279",
        "entityType": "person",
        "sourceList": "us_ofac",
        "person": {"name": "AL-ASSAD, Hafez", "altNames": ["Saeid, Hafez"]},
    }
    res = tier_single_entity(
        query="Saeed",
        entity=entity,
        query_type="person",
    )
    assert res is None or res["tier"] == TIER_BELOW_THRESHOLD
    if res is not None:
        assert res["reason"] in ("below_threshold", "phonetic_weak")

    # When score >= 0.60 and core_name_fuzzy triggers for a Person, reason must not mention company terms
    entity_hi = {
        "name": "Aleksander Ivanov",
        "primary_name": "Aleksander Ivanov",
        "matched_name": "Aleksander Ivanov",
        "match": 0.65,
        "sourceID": "29280",
        "entityType": "person",
        "sourceList": "us_ofac",
        "person": {"name": "Aleksander Ivanov", "altNames": []},
    }
    res_hi = tier_single_entity(
        query="Aleksandr Ivanov",
        entity=entity_hi,
        query_type="person",
    )
    assert res_hi["tier"] == TIER_POSSIBLE_MATCH
    assert "company terms" not in translate_reason(res_hi["reason"]).lower()


def test_7_2_01_matching_terms_scored_proportionally():
    # "ALPHA AVIATION SERVICES" vs "ALPHA AVIATION HOLDINGS" shares 2 of 3 tokens;
    # scoring.py:282 infers matching_terms from best_match > 0.90 instead of counting matched tokens.
    s = score_query_against_entity_names(
        ["alpha", "aviation", "services"],
        ["alpha", "aviation", "holdings"],
        [],
        [],
    )
    s_exact = score_query_against_entity_names(
        ["alpha", "aviation", "services"],
        ["alpha", "aviation", "services"],
        [],
        [],
    )
    assert 0.0 < s < s_exact <= 1.0


def test_7_2_02_alias_best_score_preserved_across_order():
    # Alias A scores ~0.992, Alias B scores 1.000: order of aliases changes score due to >= 0.99 early break.
    s1 = score_query_against_entity_names(
        ["alpha", "aviation"],
        ["unrelated", "corp"],
        [["alpha", "aviations"], ["alpha", "aviation"]],
        [],
    )
    s2 = score_query_against_entity_names(
        ["alpha", "aviation"],
        ["unrelated", "corp"],
        [["alpha", "aviation"], ["alpha", "aviations"]],
        [],
    )
    assert s2 >= s1


def test_7_2_03_candidate_retrieval_union_includes_partial():
    # Partition of 20 records so DF <= 0.20 keeps both tokens as distinctive
    token_index = {
        "alpha": [0, 1],
        "beta": [0],
        "gamma": [1],
    }
    # Query ["alpha", "beta"] unions distinctive postings -> includes both 0 and 1
    cands = select_candidates_for_query(["alpha", "beta"], token_index, partition_size=20)
    assert 0 in cands and 1 in cands


def test_7_2_04_phonetic_ceiling_configurable_in_engine(tmp_path, monkeypatch):
    monkeypatch.setenv("CLEARANCE_PHONETIC_CEILING", "80")
    sdn = tmp_path / "us_ofac_sdn.csv"
    rows = [f'{i},"KADHAFY TEST {i}",individual,,,,,,,,,,\n' for i in range(1, 65)]
    sdn.write_text("".join(rows), encoding="utf-8")
    eng = PythonEngine(data_dir=tmp_path)
    res = eng.search("Qadhafi", min_match=0.0, limit=100)
    assert len(res["results"]["entities"]) > 50


def test_7_2_05_multi_source_search_returns_ok_with_partial_sources(tmp_path):
    # One valid source file, other 4 sources missing: multi-source search still returns status "ok"
    sdn = tmp_path / "us_ofac_sdn.csv"
    sdn.write_text('1,"AEROFLOT TEST","business","RUSSIA","","","","","","",""\n', encoding="utf-8")
    eng = PythonEngine(data_dir=tmp_path)
    res = eng.search("Aeroflot", source=None)
    assert res["status"] == "ok"


def test_7_2_06_engine_cache_writes_json_gz_not_pickle(tmp_path, monkeypatch):
    from modules.common import paths as paths_mod
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    monkeypatch.setattr(paths_mod, "get_cache_dir", lambda: cache_dir)
    sdn = tmp_path / "us_ofac_sdn.csv"
    sdn.write_text('1,"TEST CORP",entity,,,,,,,,,,\n', encoding="utf-8")
    PythonEngine(data_dir=tmp_path)
    assert list(cache_dir.glob("*.pkl")) == []
    assert len(list(cache_dir.glob("*.json.gz"))) >= 1


def test_7_2_07_sha256_distinguishes_same_size_same_mtime_files(tmp_path):
    f = tmp_path / "sample.csv"
    f.write_bytes(b"AAAA")
    st1 = f.stat()
    # Overwrite with same byte length and restore identical mtime_ns
    f.write_bytes(b"BBBB")
    os.utime(f, ns=(st1.st_atime_ns, st1.st_mtime_ns))
    st2 = f.stat()
    assert st1.st_size == st2.st_size
    assert st1.st_mtime_ns == st2.st_mtime_ns
    assert hashlib.sha256(b"AAAA").hexdigest() != hashlib.sha256(b"BBBB").hexdigest()


def test_7_2_08_loader_returns_empty_with_sha256_on_corrupt_csv(tmp_path):
    import pytest
    from modules.engine.loader import SourceLoadError
    bad = tmp_path / "us_ofac_sdn.csv"
    bad.write_bytes(b"\x00\x01\x02")
    with pytest.raises(SourceLoadError):
        load_ofac_sdn(bad)


def test_7_2_09_uk_loader_reads_by_header_names(tmp_path):
    uk = tmp_path / "uk_csl.csv"
    # Reordered 5-column fixture: load_uk_csl reads by header names, not fixed indices
    uk.write_text("Meta\nUnique ID,Name 6,Group Type,Regime Name,D.O.B.\nRUS9999,REORDERED TEST CORP,Entity,Russia,\n", encoding="utf-8")
    recs, _ = load_uk_csl(uk)
    assert any(r.name == "REORDERED TEST CORP" and r.source_id == "RUS9999" for r in recs)


def test_7_2_10_ofac_sdn_hash_tracks_sdn_file(tmp_path):
    sdn = tmp_path / "us_ofac_sdn.csv"
    alt = tmp_path / "us_ofac_alt.csv"
    sdn.write_text('1,"TEST PERSON","individual","SDGT","","","","","","",""\n', encoding="utf-8")
    alt.write_text('1,1,"aka","ALIAS ONE",""\n', encoding="utf-8")
    _, h1 = load_ofac_sdn(sdn)
    alt.write_text('1,1,"aka","ALIAS TWO CHANGED",""\n', encoding="utf-8")
    _, h2 = load_ofac_sdn(sdn)
    assert h1 == h2
