#!/usr/bin/env python3
"""Independently extract expected_record_ids for Category A queries directly from official list files.

Does NOT import or call PythonEngine, ScreeningClient, IndiaClient, or tiering.py.
Inputs:
  - data/raw/us_ofac_sdn.csv (+ data/raw/us_ofac_alt.csv if present)
  - data/raw/us_csl.csv
  - data/raw/uk_csl.csv
  - data/raw/eu_csl.xml
  - data/raw/un_csl.xml
  - data/india/individuals_all.json
  - data/india/unlawful_associations_all_pages.html
  - data/india/first_schedule.pdf (via pypdf)
  - tests/query_set/RANDOM_QUERY_SET_v1.csv
"""

from __future__ import annotations

import csv
import html
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
QUERY_SET_PATH = ROOT / "tests" / "query_set" / "RANDOM_QUERY_SET_v1.csv"

PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)


def _norm(text: str) -> str:
    return " ".join(PUNCT_RE.sub(" ", (text or "").lower()).split())


def _tokens(text: str) -> Set[str]:
    return set(_norm(text).split())


def _load_official_records() -> List[Tuple[str, str, List[str]]]:
    """Return list of (source, record_id, [names_and_aliases])."""
    records: List[Tuple[str, str, List[str]]] = []

    # 1. US OFAC SDN CSV + ALT CSV
    ofac_names_by_id: Dict[str, List[str]] = {}
    ofac_csv = ROOT / "data" / "raw" / "us_ofac_sdn.csv"
    if ofac_csv.is_file():
        with ofac_csv.open("r", encoding="utf-8", errors="replace", newline="") as f:
            for row in csv.reader(f):
                if len(row) >= 2 and row[0].strip().isdigit():
                    rid = row[0].strip()
                    names = ofac_names_by_id.setdefault(rid, [])
                    names.append(row[1].strip())
                    if len(row) >= 12 and row[11].strip():
                        for aka in re.findall(r"a\.k\.a\.\s*'([^']+)'", row[11], flags=re.IGNORECASE):
                            names.append(aka.strip())
    ofac_alt = ROOT / "data" / "raw" / "us_ofac_alt.csv"
    if ofac_alt.is_file():
        with ofac_alt.open("r", encoding="utf-8", errors="replace", newline="") as f:
            for row in csv.reader(f):
                if len(row) >= 4 and row[0].strip().isdigit() and row[3].strip():
                    ofac_names_by_id.setdefault(row[0].strip(), []).append(row[3].strip())
    for rid, names in ofac_names_by_id.items():
        records.append(("us_ofac", rid, names))

    # 2. US CSL CSV
    us_csl = ROOT / "data" / "raw" / "us_csl.csv"
    if us_csl.is_file():
        with us_csl.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
            for row in csv.DictReader(f):
                rid = (row.get("_id") or row.get("id") or row.get("entity_number") or "").strip()
                if not rid:
                    continue
                names = [row.get("name") or ""]
                alt = row.get("alt_names") or ""
                if alt:
                    names.extend([a.strip() for a in alt.split(";") if a.strip()])
                records.append(("us_csl", rid, [n for n in names if n]))

    # 3. UK CSL CSV
    uk_csl = ROOT / "data" / "raw" / "uk_csl.csv"
    if uk_csl.is_file():
        by_uid: Dict[str, List[str]] = {}
        with uk_csl.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                uid = (row.get("Unique ID") or row.get("Group ID") or "").strip()
                if not uid:
                    continue
                parts = [
                    (row.get(k) or "").strip()
                    for k in ("Name 6", "Name 1", "Name 2", "Name 3", "Name 4", "Name 5")
                ]
                full = " ".join(p for p in parts if p).strip()
                if full:
                    by_uid.setdefault(uid, []).append(full)
        for uid, names in by_uid.items():
            records.append(("uk_csl", uid, names))

    # 4. EU CSL XML (namespace-agnostic)
    eu_xml = ROOT / "data" / "raw" / "eu_csl.xml"
    if eu_xml.is_file():
        tree = ET.parse(eu_xml)
        for ent in tree.getroot().iter():
            if not ent.tag.endswith("sanctionEntity"):
                continue
            rid = ent.attrib.get("logicalId", "").strip()
            if not rid:
                continue
            names = [
                na.attrib.get("wholeName", "").strip()
                for na in ent
                if na.tag.endswith("nameAlias") and na.attrib.get("wholeName", "").strip()
            ]
            if names:
                records.append(("eu_csl", rid, names))

    # 5. UN CSL XML
    un_xml = ROOT / "data" / "raw" / "un_csl.xml"
    if un_xml.is_file():
        tree = ET.parse(un_xml)
        for ent in tree.getroot().findall(".//INDIVIDUAL") + tree.getroot().findall(".//ENTITY"):
            rid = (ent.findtext("DATAID") or "").strip()
            if not rid:
                continue
            names: List[str] = []
            fn = " ".join(
                (ent.findtext(t) or "").strip()
                for t in ("FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME")
            ).strip()
            if fn:
                names.append(fn)
            for al in ent.findall(".//INDIVIDUAL_ALIAS/ALIAS_NAME") + ent.findall(".//ENTITY_ALIAS/ALIAS_NAME"):
                if al.text and al.text.strip():
                    names.append(al.text.strip())
            if names:
                records.append(("un_csl", rid, names))

    # 6. India MHA official files (via file parsers, not IndiaClient)
    from modules.india.parser import parse_first_schedule, parse_fourth_schedule, parse_unlawful_associations
    for src_name, parsed in [
        ("in_mha_first_schedule", parse_first_schedule()),
        ("in_mha_fourth_schedule", parse_fourth_schedule()),
        ("in_mha_unlawful_assoc", parse_unlawful_associations()),
    ]:
        for ent in parsed.get("entities") or []:
            rid = str(ent.get("id") or "")
            if not rid:
                continue
            names = [str(ent.get("name") or "")] + [str(a) for a in (ent.get("aliases") or [])]
            records.append((src_name, rid, [n for n in names if n]))

    return records


def main() -> None:
    records = _load_official_records()
    print(f"Loaded {len(records)} official records directly from snapshot files.")

    with QUERY_SET_PATH.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    fieldnames = list(rows[0].keys())
    if "expected_record_ids" not in fieldnames:
        fieldnames.append("expected_record_ids")

    needs_check: List[str] = []
    matched_count = 0
    total_a = 0

    for r in rows:
        if r["category"] != "A_known_listed":
            continue
        total_a += 1
        q = r["query"].strip()
        q_norm = _norm(q)
        q_toks = _tokens(q)
        found_ids: List[str] = []
        seen: Set[str] = set()

        for src, rid, names in records:
            for nm in names:
                n_norm = _norm(nm)
                n_toks = _tokens(nm)
                if not n_norm:
                    continue
                if q_norm == n_norm or (q_toks and q_toks.issubset(n_toks) and (len(q_toks) >= 2 or len(q_norm) >= 4)):
                    if rid not in seen:
                        seen.add(rid)
                        found_ids.append(rid)
                    break

        if found_ids:
            matched_count += 1
            r["expected_record_ids"] = "|".join(found_ids[:10])
        else:
            needs_check.append(f"{r['id']}: {q}")
            r["expected_record_ids"] = ""

    with QUERY_SET_PATH.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)

    print(f"Category A independent match: {matched_count}/{total_a}")
    if needs_check:
        print("Needs official check:")
        for nc in needs_check:
            print(" ", nc)


if __name__ == "__main__":
    main()
