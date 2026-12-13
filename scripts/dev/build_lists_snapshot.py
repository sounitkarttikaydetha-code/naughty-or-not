#!/usr/bin/env python3
"""Build reduced, pinned snapshot extracts of data/raw/* in tests/fixtures/lists_snapshot/."""

import csv
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Set

ROOT = Path(__file__).resolve().parent.parent.parent
RAW_DIR = ROOT / "data" / "raw"
OUT_DIR = ROOT / "tests" / "fixtures" / "lists_snapshot"

EXTRA_PER_LIST = 300

KEYWORDS = [
    "sberbank", "vtb bank", "aeroflot", "azur air", "utair", "s7 airlines", "siberia airlines",
    "nayara", "gulf energy", "u11100gj1989plc032116", "177387", "rus3065",
    "hafiz saeed", "dawood ibrahim", "masood azhar", "vladimir putin", "prigozhin", "wagner",
    "nicolas maduro", "rosneft", "gazprom", "lukoil", "lukashenko", "sinwar",
    "khamenei", "kim jong", "salman", "mahan air", "rossiya", "nordwind", "pobeda", "ural airlines",
    "9239458", "jaipur international", "adani airport", "air india", "indigo", "interglobe",
    "li, na", "li na", "zhang, wei", "wei, zhao", "23647", "45391",
    "15258", "qadhafi", "kadhafi", "qaddafi",
    "irgc", "islamic revolutionary guard corps",
    "6239", "125228",
]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _collect_test_ids_and_names() -> tuple[Set[str], Set[str]]:
    ids: Set[str] = set()
    names: Set[str] = set(KEYWORDS)
    gs_path = ROOT / "tests" / "golden_set.json"
    if gs_path.is_file():
        gs = json.loads(gs_path.read_text(encoding="utf-8"))
        for q, entry in gs.items():
            if len(q.strip()) >= 4:
                names.add(q.lower())
            for lst, data in entry.get("lists", {}).items():
                sid = str(data.get("source_id", "")).strip()
                if sid and sid != "—" and len(sid) >= 4:
                    ids.add(sid)
                    if sid.startswith("UN-") and len(sid[3:]) >= 4:
                        ids.add(sid[3:])
                for fld in ("primary_name", "matched_name"):
                    val = str(data.get(fld, "")).strip()
                    if val and val != "—" and len(val) >= 5:
                        names.add(val.lower())

    for p in (ROOT / "tests").glob("test_*.py"):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        for m in re.findall(r"(?:RUS\d{4}|AFG\d{4}|GAC\d{4}|QDi\.\d+|QDe\.\d+|UN-\d+|EU\.\d+\.\d+)", txt):
            ids.add(m)
            if m.startswith("UN-") and len(m[3:]) >= 4:
                ids.add(m[3:])
    return ids, names


def _matches_any(text: str, ids: Set[str], names: Set[str]) -> bool:
    low = text.lower()
    for i in ids:
        if i.lower() in low:
            return True
    for n in names:
        if len(n) >= 4 and n in low:
            return True
    return False


def build_snapshot() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ids, names = _collect_test_ids_and_names()
    manifest: Dict[str, dict] = {}

    # 1. us_ofac_sdn.csv & us_ofac_alt.csv
    sdn_src = RAW_DIR / "us_ofac_sdn.csv"
    alt_src = RAW_DIR / "us_ofac_alt.csv"
    kept_ent_nums: Set[str] = set()
    sdn_rows: List[str] = []
    extra = 0
    with sdn_src.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.strip():
                continue
            ent_num = line.split(",", 1)[0].strip().strip('"')
            if ent_num in ids or _matches_any(line, ids, names):
                sdn_rows.append(line)
                kept_ent_nums.add(ent_num)
            elif extra < EXTRA_PER_LIST:
                sdn_rows.append(line)
                kept_ent_nums.add(ent_num)
                extra += 1
    sdn_out = OUT_DIR / "us_ofac_sdn.csv"
    sdn_out.write_text("".join(sdn_rows), encoding="utf-8")

    alt_rows: List[str] = []
    with alt_src.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.strip():
                continue
            ent_num = line.split(",", 1)[0].strip().strip('"')
            if ent_num in kept_ent_nums:
                alt_rows.append(line)
    alt_out = OUT_DIR / "us_ofac_alt.csv"
    alt_out.write_text("".join(alt_rows), encoding="utf-8")

    manifest["us_ofac_sdn.csv"] = {
        "source_date": "Not stated by publisher",
        "source_sha256": _sha256(sdn_src),
        "snapshot_sha256": _sha256(sdn_out),
        "record_count": len(sdn_rows),
    }
    manifest["us_ofac_alt.csv"] = {
        "source_date": "Not stated by publisher",
        "source_sha256": _sha256(alt_src),
        "snapshot_sha256": _sha256(alt_out),
        "record_count": len(alt_rows),
    }

    # 2. us_csl.csv
    uscsl_src = RAW_DIR / "us_csl.csv"
    uscsl_rows: List[str] = []
    extra = 0
    with uscsl_src.open("r", encoding="utf-8", errors="replace") as f:
        header = f.readline()
        uscsl_rows.append(header)
        for line in f:
            if not line.strip():
                continue
            if _matches_any(line, ids, names):
                uscsl_rows.append(line)
            elif extra < EXTRA_PER_LIST:
                uscsl_rows.append(line)
                extra += 1
    uscsl_out = OUT_DIR / "us_csl.csv"
    uscsl_out.write_text("".join(uscsl_rows), encoding="utf-8")
    manifest["us_csl.csv"] = {
        "source_date": "Not stated by publisher",
        "source_sha256": _sha256(uscsl_src),
        "snapshot_sha256": _sha256(uscsl_out),
        "record_count": len(uscsl_rows) - 1,
    }

    # 3. uk_csl.csv
    uk_src = RAW_DIR / "uk_csl.csv"
    uk_rows: List[str] = []
    extra = 0
    uk_date = "Not stated by publisher"
    with uk_src.open("r", encoding="utf-8", errors="replace") as f:
        line1 = f.readline()
        line2 = f.readline()
        uk_rows.append(line1)
        uk_rows.append(line2)
        m = re.search(r"Report Date:\s*(.+)", line1)
        if m:
            uk_date = m.group(1).strip()
        for line in f:
            if not line.strip():
                continue
            if _matches_any(line, ids, names):
                uk_rows.append(line)
            elif extra < EXTRA_PER_LIST:
                uk_rows.append(line)
                extra += 1
    uk_out = OUT_DIR / "uk_csl.csv"
    uk_out.write_text("".join(uk_rows), encoding="utf-8")
    manifest["uk_csl.csv"] = {
        "source_date": uk_date,
        "source_sha256": _sha256(uk_src),
        "snapshot_sha256": _sha256(uk_out),
        "record_count": len(uk_rows) - 2,
    }

    # 4. eu_csl.xml
    eu_src = RAW_DIR / "eu_csl.xml"
    eu_tree = ET.parse(eu_src)
    eu_root = eu_tree.getroot()
    eu_date = eu_root.attrib.get("generationDate", "Not stated by publisher")[:10]
    ns_eu = ""
    if eu_root.tag.startswith("{"):
        ns_eu = eu_root.tag.split("}")[0] + "}"
        ET.register_namespace("", ns_eu[1:-1])
    kept_eu = []
    extra = 0
    for elem in list(eu_root):
        raw_xml = ET.tostring(elem, encoding="unicode")
        lid = elem.attrib.get("logicalId", "")
        if lid in ids or _matches_any(raw_xml, ids, names):
            kept_eu.append(elem)
        elif extra < EXTRA_PER_LIST:
            kept_eu.append(elem)
            extra += 1
        eu_root.remove(elem)
    for elem in kept_eu:
        eu_root.append(elem)
    eu_out = OUT_DIR / "eu_csl.xml"
    eu_tree.write(eu_out, encoding="utf-8", xml_declaration=True)
    manifest["eu_csl.xml"] = {
        "source_date": eu_date,
        "source_sha256": _sha256(eu_src),
        "snapshot_sha256": _sha256(eu_out),
        "record_count": len(kept_eu),
    }

    # 5. un_csl.xml
    un_src = RAW_DIR / "un_csl.xml"
    un_tree = ET.parse(un_src)
    un_root = un_tree.getroot()
    un_date = un_root.attrib.get("dateGenerated", "Not stated by publisher")[:10]
    un_count = 0
    for container_tag in ("INDIVIDUALS", "ENTITIES"):
        container = un_root.find(container_tag)
        if container is None:
            continue
        kept_un = []
        extra = 0
        for elem in list(container):
            raw_xml = ET.tostring(elem, encoding="unicode")
            if _matches_any(raw_xml, ids, names):
                kept_un.append(elem)
            elif extra < EXTRA_PER_LIST // 2:
                kept_un.append(elem)
                extra += 1
            container.remove(elem)
        for elem in kept_un:
            container.append(elem)
        un_count += len(kept_un)
    un_out = OUT_DIR / "un_csl.xml"
    un_tree.write(un_out, encoding="utf-8", xml_declaration=True)
    manifest["un_csl.xml"] = {
        "source_date": un_date,
        "source_sha256": _sha256(un_src),
        "snapshot_sha256": _sha256(un_out),
        "record_count": un_count,
    }

    (OUT_DIR / "MANIFEST.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("Snapshot built:", json.dumps(manifest, indent=2))


if __name__ == "__main__":
    build_snapshot()
