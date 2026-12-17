"""KYC Annexure 1 (04.11.2026 draft) Word & Excel importer + integrated screening."""

from __future__ import annotations

import io
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple, Union

import openpyxl
import yaml

try:
    import docx
except ImportError:
    docx = None  # type: ignore[assignment]

from modules.aviation.client import AviationClient
from modules.ownership.models import Counterparty, Holding, KeyPerson
from modules.registries.mca import MCARegistry
from modules.screening.risk_rating import compute_counterparty_risk_rating
from modules.screening.tiering import screen_query_all_lists

DEFAULT_KYC_MAPPING = "kyc_annexure1_draft_2026-11-04.yaml"
MAPPINGS_DIR = Path(__file__).resolve().parents[2] / "config" / "import_mappings"


def load_kyc_mapping(mapping_name: str = DEFAULT_KYC_MAPPING) -> Dict[str, Any]:
    path = MAPPINGS_DIR / mapping_name
    if not path.is_file():
        raise FileNotFoundError(f"KYC mapping file not found: {mapping_name}")
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s%/]", " ", (s or "").strip().lower())).strip()


def _match_key(label: str, aliases: List[str]) -> bool:
    nl = _norm(label)
    return any(nl == _norm(a) or _norm(a) in nl for a in aliases)


def _split_list(val: Any) -> List[str]:
    if not val:
        return []
    if isinstance(val, (list, tuple)):
        return [str(x).strip() for x in val if str(x).strip()]
    return [x.strip() for x in re.split(r"[;\n,|]+", str(val)) if x.strip()]


def _is_yes(val: Any) -> bool:
    return str(val or "").strip().lower() in {"yes", "y", "true", "1", "received", "verified"}


def _parse_kv_rows(rows: List[Tuple[str, str]], fields_cfg: Dict[str, List[str]], out: Dict[str, Any]) -> None:
    for k, v in rows:
        if not k:
            continue
        for canonical_key, aliases in fields_cfg.items():
            if _match_key(k, aliases):
                out[canonical_key] = v
                break


def _parse_table_rows(
    header: List[str],
    data_rows: List[List[str]],
    cols_cfg: Dict[str, List[str]],
) -> List[Dict[str, str]]:
    col_idx: Dict[str, int] = {}
    for c_key, aliases in cols_cfg.items():
        for idx, h in enumerate(header):
            if _match_key(h, aliases):
                col_idx[c_key] = idx
                break
    out: List[Dict[str, str]] = []
    for row in data_rows:
        if not any(str(x or "").strip() for x in row):
            continue
        item = {}
        for c_key, idx in col_idx.items():
            item[c_key] = str(row[idx] or "").strip() if idx < len(row) else ""
        if any(item.values()):
            out.append(item)
    return out


def parse_kyc_annexure1_2026_11_04(
    source: Union[bytes, str, Path],
    *,
    filename: str = "",
    mapping_name: str = DEFAULT_KYC_MAPPING,
) -> Dict[str, Any]:
    """Parse a filled 04.11.2026 Annexure 1 KYC form (Word .docx or Excel .xlsx). Raises ValueError on unknown layout."""
    cfg = load_kyc_mapping(mapping_name)
    secs = cfg.get("sections") or {}
    parsed: Dict[str, Any] = {
        "mapping_version": cfg.get("version"),
        "section_a": {},
        "ubo_control": [],
        "parent_shareholders": [],
        "nexus_and_history": {},
        "section_b": {},
        "aircraft": {},
        "non_aeronautical": {},
        "cargo": {},
        "section_c_documents": {},
    }

    is_docx = filename.lower().endswith(".docx") or (isinstance(source, (str, Path)) and str(source).lower().endswith(".docx"))
    if not filename and isinstance(source, bytes) and source[:2] == b"PK":
        # Distinguish docx vs xlsx by inspecting zip entries
        import zipfile
        with zipfile.ZipFile(io.BytesIO(source)) as zf:
            is_docx = "word/document.xml" in zf.namelist()

    if is_docx:
        if docx is None:
            raise RuntimeError("python-docx is required to import Word KYC questionnaires.")
        doc = docx.Document(str(source) if isinstance(source, (str, Path)) else io.BytesIO(source))
        for tbl in doc.tables:
            rows = [[c.text.strip() for c in r.cells] for r in tbl.rows]
            if not rows:
                continue
            header = rows[0]
            # Check if table matches ubo_control or parent_shareholders multi-column table
            ubo_cols = secs.get("ubo_control", {}).get("columns", {})
            par_cols = secs.get("parent_shareholders", {}).get("columns", {})
            if len(header) >= 3 and any(_match_key(h, ubo_cols.get("ownership_pct", [])) for h in header) and any(
                _match_key(h, ubo_cols.get("nationality", []) + ubo_cols.get("declared_sanctions_status", [])) for h in header
            ):
                parsed["ubo_control"].extend(_parse_table_rows(header, rows[1:], ubo_cols))
            elif len(header) >= 3 and any(_match_key(h, par_cols.get("country_of_incorporation", [])) for h in header):
                parsed["parent_shareholders"].extend(_parse_table_rows(header, rows[1:], par_cols))
            else:
                kv = [(r[0], r[1] if len(r) > 1 else "") for r in rows]
                for sec_key, dst_key in (
                    ("section_a_entity", "section_a"),
                    ("nexus_and_history", "nexus_and_history"),
                    ("section_b_transaction", "section_b"),
                    ("aircraft", "aircraft"),
                    ("non_aeronautical", "non_aeronautical"),
                    ("cargo", "cargo"),
                    ("section_c_documents", "section_c_documents"),
                ):
                    _parse_kv_rows(kv, secs.get(sec_key, {}).get("fields", {}), parsed[dst_key])
    else:
        wb = openpyxl.load_workbook(
            str(source) if isinstance(source, (str, Path)) else io.BytesIO(source),
            data_only=True,
        )
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows = [[str(c or "").strip() for c in r] for r in ws.iter_rows(values_only=True)]
            rows = [r for r in rows if any(r)]
            if not rows:
                continue
            sn = _norm(sheet_name)
            matched_section = False
            for sec_key in ("ubo_control", "parent_shareholders"):
                aliases = secs.get(sec_key, {}).get("sheet_aliases", [])
                if any(_norm(a) in sn for a in aliases):
                    parsed[sec_key].extend(_parse_table_rows(rows[0], rows[1:], secs[sec_key].get("columns", {})))
                    matched_section = True
                    break
            if matched_section:
                continue
            kv = [(r[0], r[1] if len(r) > 1 else "") for r in rows]
            for sec_key, dst_key in (
                ("section_a_entity", "section_a"),
                ("nexus_and_history", "nexus_and_history"),
                ("section_b_transaction", "section_b"),
                ("aircraft", "aircraft"),
                ("non_aeronautical", "non_aeronautical"),
                ("cargo", "cargo"),
                ("section_c_documents", "section_c_documents"),
            ):
                _parse_kv_rows(kv, secs.get(sec_key, {}).get("fields", {}), parsed[dst_key])

    if not parsed["section_a"].get("legal_name"):
        raise ValueError(
            "Unknown or invalid KYC questionnaire layout: missing Section A 'Legal Name'. "
            "Please use the AAHL Sanctions Compliance SOP Annexure 1 (04.11.2026 draft) template."
        )

    # Normalize indirect chains without chain specification
    chain_fb = cfg.get("chain_fallback", "Chain not specified")
    for grp in ("ubo_control", "parent_shareholders"):
        for item in parsed[grp]:
            if "indirect" in str(item.get("holding_mode", "")).lower():
                item["chain_note"] = chain_fb

    # Document verification status
    docs = parsed["section_c_documents"]
    docs_seen = {
        "ownership_chart": _is_yes(docs.get("ownership_chart")),
        "id_proof": _is_yes(docs.get("id_proof")),
        "incorporation_cert": _is_yes(docs.get("incorporation_cert")),
    }
    parsed["documents_seen"] = docs_seen
    parsed["verification_level"] = (
        "Document seen" if (docs_seen["ownership_chart"] and docs_seen["id_proof"]) else cfg.get("verification_default", "Self-declared")
    )
    return parsed


def screen_kyc_annexure1(
    parsed: Dict[str, Any],
    *,
    mca: Optional[MCARegistry] = None,
    screen_fn: Any = None,
) -> Dict[str, Any]:
    """Screen every party, alias, tail number, and nexus factor from a parsed Annexure 1 form."""
    sa = parsed["section_a"]
    legal_name = sa["legal_name"]
    jurisdiction = sa.get("jurisdiction", "")
    reg_no = sa.get("registration_number", "")
    scr = screen_fn or (lambda q, qt="organisation": screen_query_all_lists(q, query_type=qt))

    # Gather all parties to screen
    parties_to_screen: List[Tuple[str, str, str]] = [(legal_name, "organisation", "Counterparty Legal Name")]
    for tn in _split_list(sa.get("trading_names")):
        parties_to_screen.append((tn, "organisation", "Trading Name / Alias"))
    if sa.get("authorised_signatory"):
        parties_to_screen.append((sa["authorised_signatory"], "person", "Authorised Signatory"))

    for ubo in parsed.get("ubo_control", []):
        if ubo.get("name"):
            parties_to_screen.append((ubo["name"], "person", "UBO / Controller (>=20%)"))
    for par in parsed.get("parent_shareholders", []):
        if par.get("name"):
            parties_to_screen.append((par["name"], "organisation", "Parent / Shareholder (>=20%)"))

    ac = parsed.get("aircraft", {})
    for fld, lbl in (
        ("operator", "Aircraft Operator"),
        ("marketing_airline", "Marketing Airline"),
        ("lessor", "Aircraft Lessor"),
        ("charterer", "Aircraft Charterer"),
        ("handling_agent", "Handling Agent"),
    ):
        if ac.get(fld):
            parties_to_screen.append((ac[fld], "airline" if "airline" in fld or fld == "operator" else "organisation", lbl))
    for prev_owner in _split_list(ac.get("ownership_history_10yr")):
        parties_to_screen.append((prev_owner, "organisation", "10-Year Aircraft Ownership History"))

    na = parsed.get("non_aeronautical", {})
    for fld, lbl in (
        ("sub_concessionaire", "Sub-Concessionaire"),
        ("franchisor_brand_owner", "Franchisor / Brand Owner"),
    ):
        if na.get(fld):
            parties_to_screen.append((na[fld], "organisation", lbl))
    for subc in _split_list(na.get("material_subcontractors")):
        parties_to_screen.append((subc, "organisation", "Material Subcontractor"))

    cg = parsed.get("cargo", {})
    for fld, lbl in (
        ("consignor", "Cargo Consignor"),
        ("consignee", "Cargo Consignee"),
        ("forwarder", "Cargo Forwarder"),
        ("carrier", "Cargo Carrier"),
        ("end_user", "Cargo End User"),
    ):
        if cg.get(fld):
            parties_to_screen.append((cg[fld], "organisation", lbl))

    screened_parties: List[Dict[str, Any]] = []
    for pname, qtype, role in parties_to_screen:
        res = scr(pname, qtype)
        screened_parties.append({"name": pname, "query_type": qtype, "role": role, "results": res})

    # Aircraft tail number -> BIS check
    bis_check = None
    if ac.get("tail_number"):
        bis_check = AviationClient().screen_aircraft(ac["tail_number"])

    # MCA CIN check where Indian
    mca_check = None
    if mca is not None and reg_no and ("india" in jurisdiction.lower() or reg_no.upper().startswith(("L", "U"))):
        mca_check = mca.verify_cin(reg_no)

    # Nexus & country risk
    nx = parsed.get("nexus_and_history", {})
    nexus_yes = any(_is_yes(nx.get(k)) for k in ("sanctions_enforcement_history", "russia_nexus", "iran_nexus"))
    route_countries = []
    for c_field in (
        jurisdiction,
        parsed.get("section_b", {}).get("place_of_performance", ""),
        ac.get("route_countries", ""),
        ac.get("transit_airports", ""),
        cg.get("country_of_origin", ""),
        cg.get("transit_country", ""),
        cg.get("re_export_destination", ""),
    ):
        route_countries.extend(_split_list(c_field))

    risk_rating = compute_counterparty_risk_rating(
        counterparty_name=legal_name,
        ownership_findings={
            "sanctions_enforcement_history": _is_yes(nx.get("sanctions_enforcement_history")),
            "russia_iran_nexus": _is_yes(nx.get("russia_nexus")) or _is_yes(nx.get("iran_nexus")),
            "route_countries": route_countries,
            "data_quality": parsed["verification_level"],
        },
        inherent_inputs={
            "jurisdiction": jurisdiction,
            "sanctions_enforcement_history": _is_yes(nx.get("sanctions_enforcement_history")),
            "russia_iran_nexus": _is_yes(nx.get("russia_nexus")) or _is_yes(nx.get("iran_nexus")),
            "route_countries": route_countries,
        },
    )
    if nexus_yes:
        risk_rating = dict(risk_rating)
        risk_rating["inherent_score"] = int(risk_rating.get("inherent_score", 0)) + 20
        risk_rating["nexus_elevated"] = True

    return {
        "parsed": parsed,
        "screened_parties": screened_parties,
        "bis_aircraft_check": bis_check,
        "mca_cin_check": mca_check,
        "risk_rating": risk_rating,
    }
