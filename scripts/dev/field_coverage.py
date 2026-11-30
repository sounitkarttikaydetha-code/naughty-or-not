"""
Field-coverage audit script (real verification, no hardcoded Yes/No).
Parses each raw source file, then checks each field against:
1. Local records table (screening.db via get_record)
2. Rendered full record (build_structured_record_sections)
3. PDF Full records appendix (real generate_pdf_report + pypdf)
4. Excel Full records sheet (real generate_excel_report + openpyxl)
"""

import csv
import json
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

import openpyxl
from pypdf import PdfReader

from modules.common.records_store import (
    build_structured_record_sections,
    get_connection,
    get_record,
    init_records_table,
    populate_records_cache,
)
from modules.reporting.generator import generate_reports

RAW_DIR = ROOT / "data" / "raw"


def discover_raw_fields() -> Dict[str, List[str]]:
    """Parse raw source files to discover actual field names."""
    fields: Dict[str, List[str]] = {}

    # 1. us_ofac (positional SDN CSV + alt.csv)
    if (RAW_DIR / "us_ofac_sdn.csv").is_file():
        fields["us_ofac"] = [
            "ent_num", "sdn_name", "sdn_type", "program", "title",
            "call_sign", "vessel_type", "tonnage", "grt", "vessel_flag",
            "vessel_owner", "remarks",
        ]
        if (RAW_DIR / "us_ofac_alt.csv").is_file():
            fields["us_ofac"].append("alt_names")

    # 2. us_csl
    us_csl_path = RAW_DIR / "us_csl.csv"
    if us_csl_path.is_file():
        with open(us_csl_path, "r", encoding="utf-8", errors="ignore") as f:
            header = next(csv.reader(f), [])
            fields["us_csl"] = [c.strip() for c in header if c.strip()]

    # 3. uk_csl
    uk_csl_path = RAW_DIR / "uk_csl.csv"
    if uk_csl_path.is_file():
        with open(uk_csl_path, "r", encoding="utf-8", errors="ignore") as f:
            r = csv.reader(f)
            h1 = next(r, [])
            h2 = next(r, [])
            header = h2 if len(h2) >= 5 else h1
            fields["uk_csl"] = [c.strip() for c in header if c.strip()]

    # 4. eu_csl (discover tags/attributes from first 20 sanctionEntity elements)
    eu_path = RAW_DIR / "eu_csl.xml"
    if eu_path.is_file():
        eu_keys: List[str] = []
        seen = set()
        count = 0
        for _, elem in ET.iterparse(str(eu_path), events=("end",)):
            if elem.tag.split("}")[-1] == "sanctionEntity":
                for k in elem.attrib:
                    if k not in seen:
                        seen.add(k)
                        eu_keys.append(k)
                for child in elem:
                    t = child.tag.split("}")[-1]
                    if t not in seen:
                        seen.add(t)
                        eu_keys.append(t)
                elem.clear()
                count += 1
                if count >= 20:
                    break
        fields["eu_csl"] = eu_keys

    # 5. un_csl (discover tags from first 20 INDIVIDUAL/ENTITY elements)
    un_path = RAW_DIR / "un_csl.xml"
    if un_path.is_file():
        un_keys: List[str] = []
        seen = set()
        count = 0
        for _, elem in ET.iterparse(str(un_path), events=("end",)):
            if elem.tag.split("}")[-1] in ("INDIVIDUAL", "ENTITY"):
                for child in elem:
                    t = child.tag.split("}")[-1]
                    if t not in seen:
                        seen.add(t)
                        un_keys.append(t)
                elem.clear()
                count += 1
                if count >= 20:
                    break
        fields["un_csl"] = un_keys

    return fields


def _sample_records_for_source(src: str, limit: int = 5) -> List[Dict[str, Any]]:
    conn = get_connection()
    try:
        init_records_table(conn)
        rows = conn.execute(
            "SELECT record_id FROM records WHERE source_id = ? LIMIT ?",
            (src, limit),
        ).fetchall()
    finally:
        conn.close()
    out = []
    for (rid,) in rows:
        rec = get_record(src, rid)
        if rec:
            out.append(rec)
    return out


def _value_present_in_text(val: str, haystack: str) -> bool:
    s = str(val or "").strip()
    if not s or s in ("-0-", "None", "null", "—"):
        return False
    return s[:40].lower() in haystack.lower()


def main() -> int:
    populate_records_cache()
    raw_fields = discover_raw_fields()

    rows_out: List[Dict[str, str]] = []
    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        for src, field_list in raw_fields.items():
            samples = _sample_records_for_source(src, limit=5)
            if not samples:
                for f_name in field_list:
                    rows_out.append({
                        "source": src,
                        "field": f_name,
                        "stored": "No",
                        "shown_on_screen": "No",
                        "in_pdf": "No",
                        "in_excel": "No",
                    })
                continue

            # Build real PDF and Excel for the sample hits
            hits = [
                {
                    "source_list": src,
                    "source_id": str(s.get("sourceID") or ""),
                    "primary_name": s.get("name") or "",
                    "matched_name": s.get("name") or "",
                    "tier": "POTENTIAL_MATCH",
                    "score": 1.0,
                    "reason": "field_coverage_audit",
                }
                for s in samples
            ]
            res_payload = {
                "query": f"audit_{src}",
                "search_type": "organisation",
                "overall_tier": "POTENTIAL_MATCH",
                "overall_banner": "POTENTIAL_MATCH",
                "results_by_source": {src: {"best_hit": hits[0], "red_hits": hits, "orange_hits": [], "info_hits": []}},
                "all_hits": hits,
            }
            pdf_path, xlsx_path = generate_reports(
                search_type="organisation",
                inputs={"name": f"audit_{src}"},
                overall_banner="POTENTIAL_MATCH",
                source_statuses=[{"source": src, "status": "LOADED" if samples else "MISSING"}],
                sanctions_hits=hits,
                include_full_records=True,
                skip_self_check=True,
            )

            pdf_text = "\n".join(page.extract_text() or "" for page in PdfReader(str(pdf_path)).pages)
            wb = openpyxl.load_workbook(str(xlsx_path), data_only=True)
            excel_text = "\n".join(
                str(cell)
                for sheet in wb.worksheets
                for row in sheet.iter_rows(values_only=True)
                for cell in row
                if cell is not None
            )

            # Screen sections text across sample records
            screen_text = ""
            for s in samples:
                secs = build_structured_record_sections(s, source_id=src)
                for sec_items in secs.values():
                    for k, v in sec_items:
                        screen_text += f" {k} {v}"

            for f_name in field_list:
                # Find a sample that has a non-empty value for f_name
                sample_val = ""
                stored = False
                for s in samples:
                    rf = s.get("raw_fields") or {}
                    sd = s.get("sourceData") or {}
                    if f_name in rf and str(rf[f_name]).strip():
                        stored = True
                        sample_val = str(rf[f_name]).strip()
                        break
                    if f_name in sd and str(sd[f_name]).strip():
                        stored = True
                        sample_val = str(sd[f_name]).strip()
                        break
                    if f_name in s and str(s[f_name]).strip():
                        stored = True
                        sample_val = str(s[f_name]).strip()
                        break

                shown = bool(stored and _value_present_in_text(sample_val, screen_text))
                in_pdf = bool(stored and _value_present_in_text(sample_val, pdf_text))
                in_excel = bool(stored and _value_present_in_text(sample_val, excel_text))

                rows_out.append({
                    "source": src,
                    "field": f_name,
                    "stored": "Yes" if stored else "No",
                    "shown_on_screen": "Yes" if shown else "No",
                    "in_pdf": "Yes" if in_pdf else "No",
                    "in_excel": "Yes" if in_excel else "No",
                })

    out_md = ROOT / "reviews" / "field_coverage.md"
    out_md.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Field Coverage Audit (Computed)",
        "",
        "| Source | Field in Raw File | Stored | Shown on Screen | In PDF | In Excel |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows_out:
        lines.append(
            f"| {r['source']} | `{r['field']}` | {r['stored']} | {r['shown_on_screen']} | {r['in_pdf']} | {r['in_excel']} |"
        )
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    yes_all = sum(1 for r in rows_out if r["stored"] == "Yes" and r["shown_on_screen"] == "Yes" and r["in_pdf"] == "Yes" and r["in_excel"] == "Yes")
    print(f"Field coverage computed: {len(rows_out)} fields checked, {yes_all} fully covered across all 4 surfaces.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
