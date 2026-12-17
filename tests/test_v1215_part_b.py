"""Tests for v1.2.15 Part B (registries, B0 KYC 2026-11-04 Word/Excel, B1 corroboration, B2 privacy, B3 socket isolation)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import socket

import docx
import openpyxl
import pytest

from modules.ftm import StatementStore
from modules.ownership.importer import list_available_mappings
from modules.ownership.kyc_importer import (
    DEFAULT_KYC_MAPPING,
    parse_kyc_annexure1_2026_11_04,
    screen_kyc_annexure1,
)
from modules.registries import (
    BODSRegistry,
    GLEIFRegistry,
    IndiaExchangeRegistry,
    MCARegistry,
    SEBIClient,
    SECEdgarClient,
    corroborate_ownership_structure,
)


def _sample_mca() -> MCARegistry:
    mca = MCARegistry(as_of_date="2026-11-30")
    csv_txt = "\n".join([
        "CIN,CompanyName,CompanyStatus,DateOfRegistration,PaidupCapital,Registered_Office_Address",
        "U63090MH2020PTC123456,Alpha Ground Services Private Limited,Active,2020-05-12,5000000,100 Airport Rd Mumbai",
        "U74999DL2015PTC999999,Struck Off Trading Pvt Ltd,Strike Off,2015-03-01,200000,22 Connaught Place Delhi",
        "U99999MH2026PTC888888,Quick Shell Ventures Pvt Ltd,Active,2026-08-01,50000,12 Shell Tower Mumbai",
        "U99999MH2026PTC888881,Shell Two Pvt Ltd,Active,2024-01-01,500000,12 Shell Tower Mumbai",
        "U99999MH2026PTC888882,Shell Three Pvt Ltd,Active,2024-01-01,500000,12 Shell Tower Mumbai",
        "U99999MH2026PTC888883,Shell Four Pvt Ltd,Active,2024-01-01,500000,12 Shell Tower Mumbai",
        "U99999MH2026PTC888884,Shell Five Pvt Ltd,Active,2024-01-01,500000,12 Shell Tower Mumbai",
    ])
    mca.load_csv_text(csv_txt)
    return mca


def test_b_mca_valid_struck_off_unknown_and_shell_indicators():
    mca = _sample_mca()
    ref = datetime(2026, 12, 17, tzinfo=timezone.utc)

    ok = mca.verify_cin("U63090MH2020PTC123456", reference_date=ref)
    assert ok["found"] is True and ok["status"] == "Active"
    assert ok["as_of_label"] == "as of 2026-11-30"
    assert "Directors are not in bulk data" in ok["directors_note"]
    assert ok["shell_indicators"] == []

    struck = mca.verify_cin("U74999DL2015PTC999999", reference_date=ref)
    assert struck["found"] is True and struck["flags"]

    unk = mca.verify_cin("U00000XX2020PTC000000", reference_date=ref)
    assert unk["found"] is False and unk["flags"]

    shell = mca.verify_cin("U99999MH2026PTC888888", reference_date=ref)
    assert any("Incorporated < 12 months" in s for s in shell["shell_indicators"])
    assert any("Very low paid-up capital" in s for s in shell["shell_indicators"])
    assert any("High address density" in s for s in shell["shell_indicators"])


def test_b_gleif_parent_chain_and_reporting_exception():
    g = GLEIFRegistry()
    g.load_l1_json([
        {"lei": "LEI001", "legalName": "Child Logistics Ltd", "jurisdiction": "IN", "status": "ACTIVE"},
        {"lei": "LEI002", "legalName": "Direct Parent Corp", "jurisdiction": "AE", "status": "ACTIVE"},
        {"lei": "LEI003", "legalName": "Ultimate Holding PLC", "jurisdiction": "GB", "status": "ACTIVE"},
    ])
    g.load_l2_json([
        {"child_lei": "LEI001", "parent_lei": "LEI002", "relationship_type": "IS_DIRECTLY_CONSOLIDATED_BY"},
        {"child_lei": "LEI001", "parent_lei": "LEI003", "relationship_type": "IS_ULTIMATELY_CONSOLIDATED_BY"},
        {"child_lei": "LEI002", "exception_reason": "NATURAL_PERSONS"},
    ])
    res = g.lookup("LEI001")
    assert res["found"] is True
    assert "accounting parent (GLEIF), not ownership percentage or UBO" in res["label"]
    assert res["direct_parent"]["legal_name"] == "Direct Parent Corp"
    assert res["ultimate_parent"]["legal_name"] == "Ultimate Holding PLC"
    assert g.lookup("LEI002")["reporting_exceptions"][0]["reason"] == "NATURAL_PERSONS"


def test_b_bods_corroboration_undeclared_owner_and_non_open_licence_skip(tmp_path: Path):
    bods = BODSRegistry()
    bods.load_statements([
        {"statementType": "entityStatement", "statementID": "E1", "name": "Target UK Ltd", "license": "OGL-UK-3.0"},
        {"statementType": "personStatement", "statementID": "P1", "names": [{"fullName": "Alice Owner"}], "license": "OGL-UK-3.0"},
        {"statementType": "personStatement", "statementID": "P2", "names": [{"fullName": "Hidden Controller"}], "license": "OGL-UK-3.0"},
        {
            "statementType": "ownershipOrControlStatement",
            "statementID": "O1",
            "subject": {"describedByEntityStatement": "E1"},
            "interestedParty": {"describedByPersonStatement": "P1"},
            "interests": [{"share": {"exact": 60.0}}],
            "license": "OGL-UK-3.0",
        },
        {
            "statementType": "ownershipOrControlStatement",
            "statementID": "O2",
            "subject": {"describedByEntityStatement": "E1"},
            "interestedParty": {"describedByPersonStatement": "P2"},
            "interests": [{"share": {"exact": 30.0}}],
            "license": "OGL-UK-3.0",
        },
        {"statementType": "entityStatement", "statementID": "E_PROP", "name": "Closed Data Co", "license": "PROPRIETARY-NO-REUSE"},
    ])
    assert "unknown" in bods.skipped_datasets or len(bods.skipped_datasets) == 1
    assert "E_PROP" not in bods.entities

    store = StatementStore(db_path=tmp_path / "ftm_b1.db")
    cor = corroborate_ownership_structure(
        counterparty_name="Target UK Ltd",
        declared_holdings=[{"shareholder_name": "Alice Owner", "share_pct": 60.0}],
        bods=bods,
        ftm_store=store,
    )
    assert cor["lines"][0]["verification_status"] == "Registry-corroborated"
    assert any(f["code"] == "BODS_UNDECLARED_OWNER" for f in cor["flags"])
    assert store.count_statements("open_ownership_bods") > 0


def test_b_sec_nse_bse_and_sebi_watchlists():
    sec = SECEdgarClient()
    subs = sec.parse_exhibit_21_subsidiaries("Parent Inc", "Sub Alpha LLC | Delaware\nSub Beta Ltd | UK")
    assert len(subs) == 2
    holders = sec.parse_schedule_13_holders("Parent Inc", [{"holder_name": "Vanguard", "percent_of_class": 8.2}, {"holder_name": "Small", "percent_of_class": 2.0}])
    assert len(holders) == 1
    with pytest.raises(ValueError):
        sec.fetch_submissions_json("0000320193") if False else sec._validate_url("https://evil.example.com/x")

    exch = IndiaExchangeRegistry()
    pol = exch.get_access_policy()
    assert pol["automated_access_permitted"] is False and "nseindia.com" in pol["nse_manual_check_url"]
    with pytest.raises(PermissionError):
        exch.admin_import_reg31_json("Test Co", {}, is_admin=False)
    exch.admin_import_reg31_json("Test Co", {"promoters": [{"name": "Promoter A", "share_pct": 52.0}]}, is_admin=True)
    assert exch.lookup("Test Co")["found"] is True

    sebi = SEBIClient()
    sebi.load_records([{"id": "WTM/01", "name": "Fraudulent Capital Ltd", "pan": "AAACF1234A", "order_date": "2026-10-01"}])
    name_only = sebi.screen("Fraudulent Capital Ltd")
    assert name_only["tier"] == "POSSIBLE_MATCH_REVIEW"
    with_id = sebi.screen("Fraudulent Capital Ltd", identifiers=["AAACF1234A"])
    assert with_id["tier"] == "POTENTIAL_MATCH"


def test_b3_socket_test_bulk_offline_and_targeted_allowlist(monkeypatch):
    def _blocked_connect(*args, **kwargs):
        raise AssertionError(f"Unexpected outbound socket connection: {args}")

    monkeypatch.setattr(socket, "create_connection", _blocked_connect)
    mca = _sample_mca()
    assert mca.verify_cin("U63090MH2020PTC123456")["found"] is True
    gleif = GLEIFRegistry()
    gleif.load_l1_json([{"lei": "LEI001", "legalName": "Test Co"}])
    assert gleif.lookup("LEI001")["found"] is True
    bods = BODSRegistry()
    bods.load_statements([{"statementType": "entityStatement", "statementID": "E1", "name": "Test Co", "license": "CC0"}])
    assert bods.get_beneficial_owners("Test Co") == []


def test_b0_kyc_2026_11_04_word_excel_and_unknown_layout_refusal(tmp_path: Path):
    # Keep 2026-10 selectable, 2026-11-04 default
    avail = {m["filename"] for m in list_available_mappings()}
    assert "kyc_annexure1_draft_2026-10.yaml" in avail
    assert DEFAULT_KYC_MAPPING in avail

    # Excel fixture
    wb = openpyxl.Workbook()
    ws_a = wb.active
    ws_a.title = "Section A"
    for row in [
        ("Legal Name", "Alpha Ground Services Private Limited"),
        ("Trading Names", "Alpha Aviation; Alpha Ground"),
        ("Jurisdiction", "India"),
        ("Date of Incorporation", "2020-05-12"),
        ("Registration Number", "U63090MH2020PTC123456"),
        ("Tax ID", "AABCA1234B"),
        ("Legal Form", "Private Limited"),
        ("Registered Address", "100 Airport Rd Mumbai"),
        ("Principal Address", "Terminal 2 Mumbai"),
        ("Business Activities", "Ground handling"),
        ("Authorised Signatory", "Vikram Mehta"),
    ]:
        ws_a.append(list(row))

    ws_ubo = wb.create_sheet("UBO & Control")
    ws_ubo.append(["Name", "Nationality", "Country of Residence", "Ownership %", "Direct / Indirect", "Declared Sanctions Status"])
    ws_ubo.append(["Rajesh Sharma", "IN", "India", "25", "Indirect", "Clean"])

    ws_par = wb.create_sheet("Parent Entities")
    ws_par.append(["Name", "Country of Incorporation", "%", "Direct / Indirect"])
    ws_par.append(["Beta Holdings Ltd", "UAE", "60", "Direct"])

    ws_nx = wb.create_sheet("Nexus & History")
    ws_nx.append(["Sanctions / Enforcement History", "No"])
    ws_nx.append(["Russia Nexus", "Yes"])
    ws_nx.append(["Iran Nexus", "No"])

    ws_b = wb.create_sheet("Section B")
    ws_b.append(["AAHL Entity", "MIAL"])
    ws_b.append(["Airport", "BOM"])
    ws_b.append(["Reference", "REF-2026-01"])
    ws_b.append(["Counterparty Role", "Operator"])
    ws_b.append(["Goods / Services", "Ground handling"])
    ws_b.append(["Place of Performance", "India"])

    ws_ac = wb.create_sheet("Aircraft")
    ws_ac.append(["Operator", "Test Air"])
    ws_ac.append(["Marketing Airline", "Test Air"])
    ws_ac.append(["Tail Number", "RA-73093"])
    ws_ac.append(["Lessor", "Alpha Leasing"])
    ws_ac.append(["Charterer", "Charter Co"])
    ws_ac.append(["Handling Agent", "Alpha Ground"])
    ws_ac.append(["10-Year Ownership History", "Old Owner Corp; Prior Aviation LLC"])
    ws_ac.append(["Route Countries", "India, UAE"])

    ws_na = wb.create_sheet("Non-Aeronautical")
    ws_na.append(["Sub-Concessionaire", "Retail Outlet Co"])
    ws_na.append(["Franchisor / Brand Owner", "Global Brand Inc"])
    ws_na.append(["Material Subcontractors", "Subcon One; Subcon Two"])

    ws_cg = wb.create_sheet("Cargo")
    ws_cg.append(["Consignor", "Shipper One"])
    ws_cg.append(["Consignee", "Receiver Two"])
    ws_cg.append(["Forwarder", "Freight Co"])
    ws_cg.append(["Carrier", "Cargo Carrier"])
    ws_cg.append(["End User", "End User Co"])
    ws_cg.append(["Country of Origin", "India"])

    ws_c = wb.create_sheet("Section C")
    ws_c.append(["Ownership Chart", "Received"])
    ws_c.append(["ID Proof", "Received"])

    xlsx_p = tmp_path / "kyc_2026_11_04.xlsx"
    wb.save(xlsx_p)

    parsed_xl = parse_kyc_annexure1_2026_11_04(xlsx_p)
    assert parsed_xl["section_a"]["legal_name"] == "Alpha Ground Services Private Limited"
    assert parsed_xl["ubo_control"][0]["chain_note"] == "Chain not specified"
    assert parsed_xl["verification_level"] == "Document seen"

    screened_xl = screen_kyc_annexure1(
        parsed_xl,
        mca=_sample_mca(),
        screen_fn=lambda q, qt="organisation": {"us_ofac": {"best_hit": {"tier": "NO_MATCH"}}},
    )
    names = {p["name"] for p in screened_xl["screened_parties"]}
    assert {"Alpha Ground Services Private Limited", "Alpha Aviation", "Vikram Mehta", "Rajesh Sharma", "Beta Holdings Ltd", "Old Owner Corp", "Retail Outlet Co", "End User Co"}.issubset(names)
    assert screened_xl["mca_cin_check"]["found"] is True
    assert screened_xl["risk_rating"]["nexus_elevated"] is True

    # Word (.docx) fixture
    d = docx.Document()
    t1 = d.add_table(rows=4, cols=2)
    for idx, (k, v) in enumerate([("Legal Name", "Alpha Ground Services Private Limited"), ("Jurisdiction", "India"), ("Registration Number", "U63090MH2020PTC123456"), ("Russia Nexus", "Yes")]):
        t1.cell(idx, 0).text = k
        t1.cell(idx, 1).text = v
    t2 = d.add_table(rows=2, cols=4)
    for ci, h in enumerate(["Name", "Nationality", "Ownership %", "Direct / Indirect"]):
        t2.cell(0, ci).text = h
    for ci, v in enumerate(["Rajesh Sharma", "IN", "25", "Indirect"]):
        t2.cell(1, ci).text = v
    docx_p = tmp_path / "kyc_2026_11_04.docx"
    d.save(docx_p)
    parsed_doc = parse_kyc_annexure1_2026_11_04(docx_p)
    assert parsed_doc["section_a"]["legal_name"] == "Alpha Ground Services Private Limited"
    assert parsed_doc["ubo_control"][0]["name"] == "Rajesh Sharma"

    # Unknown layout refused cleanly
    bad_wb = openpyxl.Workbook()
    bad_wb.active.append(["Random Column", "Value"])
    bad_p = tmp_path / "unknown_layout.xlsx"
    bad_wb.save(bad_p)
    with pytest.raises(ValueError, match="Unknown or invalid KYC questionnaire layout"):
        parse_kyc_annexure1_2026_11_04(bad_p)


def test_b2_privacy_notice_exists_with_dpdp_marker():
    txt = Path("docs/PRIVACY_NOTICE.md").read_text(encoding="utf-8")
    assert "to be confirmed by Legal/Privacy" in txt
