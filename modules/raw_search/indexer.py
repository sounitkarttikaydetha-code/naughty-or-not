"""Local Raw Index builder for Naughty or not.
Indexes official raw lists into SQLite FTS5 for full-text raw searches.
"""

import csv
csv.field_size_limit(max(csv.field_size_limit(), 50 * 1024 * 1024))
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3
import sys
import unicodedata
import defusedxml.ElementTree as ET
from defusedxml.common import DefusedXmlException
from typing import Any, Callable, Dict, List, Optional, Tuple

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

logger = logging.getLogger(__name__)

def _resolve_raw_dir() -> Path:
    import os
    raw_override = os.environ.get("NAUGHTY_RAW_DIR")
    if raw_override:
        p = Path(raw_override)
        if p.is_dir():
            return p
    try:
        from modules.common.paths import get_lists_dir, get_seed_data_dir
        active_raw = get_lists_dir() / "raw"
        if active_raw.is_dir() and any(active_raw.iterdir()):
            return active_raw
        seed_raw = get_seed_data_dir() / "raw"
        if seed_raw.is_dir() and any(seed_raw.iterdir()):
            return seed_raw
    except (ImportError, OSError) as exc:
        logger.debug("Raw indexer raw dir fallback: %s", exc)
    return Path("data/raw")

RAW_DIR = _resolve_raw_dir()
def _resolve_index_db_path() -> Path:
    try:
        from modules.common.paths import get_index_db_path
        return get_index_db_path()
    except Exception:
        return Path("data/raw_index.db")

INDEX_DB_PATH = _resolve_index_db_path()


def normalize_text_for_index(text: str) -> str:
    """Normalize text: flatten whitespaces, remove null bytes."""
    if not text:
        return ""
    return " ".join(str(text).replace("\x00", " ").split())


def get_connection(db_path: Path = INDEX_DB_PATH) -> sqlite3.Connection:
    """Open or create the SQLite FTS5 database with optimized performance pragmas."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    try:
        cur = con.cursor()
        cur.execute("PRAGMA journal_mode = WAL;")
        cur.execute("PRAGMA synchronous = NORMAL;")
        cur.execute("PRAGMA cache_size = -64000;")
        cur.execute("PRAGMA mmap_size = 268435456;")
        cur.execute("PRAGMA temp_store = MEMORY;")
    except sqlite3.Error as exc:
        logger.debug("Raw indexer SQLite pragma skipped: %s", exc)
    return con


def _resolve_aviation_file(filename: str) -> Path:
    try:
        from modules.common.paths import get_lists_dir, get_seed_data_dir
        active = get_lists_dir() / "aviation" / filename
        if active.is_file():
            return active
        seed = get_seed_data_dir() / "aviation" / filename
        if seed.is_file():
            return seed
    except (ImportError, OSError) as exc:
        logger.debug("Raw indexer raw dir fallback: %s", exc)
    return PROJECT_ROOT / "data" / "aviation" / filename


def _get_source_list_date(source_id: str, path: Optional[Path] = None) -> str:
    """Resolve list date from file content or sources_state.json; never a hardcoded date."""
    try:
        from modules.common.source_manager import extract_publication_date, load_sources_state
        if path and path.is_file():
            d, _ = extract_publication_date(source_id, path)
            if d and d != "Not stated by publisher":
                return d
        st = load_sources_state().get(source_id, {})
        pub = st.get("publication_date")
        if pub and pub not in ("Not stated by publisher", "2026-10-18", "UNKNOWN", ""):
            return pub
    except (ImportError, OSError) as exc:
        logger.debug("Raw indexer raw dir fallback: %s", exc)
    return "Not stated by publisher"


def ensure_db(con: sqlite3.Connection) -> None:
    """Create raw_index and source_meta tables if they do not exist."""
    cur = con.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS source_meta (
        source TEXT PRIMARY KEY,
        status TEXT,
        record_count INTEGER,
        list_date TEXT,
        file_path TEXT,
        file_hash TEXT,
        last_indexed TEXT
    );
    """)
    try:
        cur.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS raw_index USING fts5(
            source UNINDEXED,
            record_id,
            primary_name,
            all_names,
            all_text,
            source_url UNINDEXED,
            list_date UNINDEXED,
            tokenize='trigram'
        );
        """)
    except sqlite3.OperationalError:
        cur.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS raw_index USING fts5(
            source UNINDEXED,
            record_id,
            primary_name,
            all_names,
            all_text,
            source_url UNINDEXED,
            list_date UNINDEXED,
            tokenize='unicode61 remove_diacritics 2'
        );
        """)
    con.commit()


def init_db(con: sqlite3.Connection) -> None:
    """Initialize the FTS5 virtual table and metadata tables (clean recreate)."""
    cur = con.cursor()
    cur.execute("DROP TABLE IF EXISTS raw_index;")
    cur.execute("DROP TABLE IF EXISTS source_meta;")
    con.commit()
    ensure_db(con)



def parse_ofac_sdn(path: Path) -> List[Tuple[str, str, str, str, str, str, str]]:
    """Parse US OFAC SDN CSV."""
    records = []
    if not path.is_file():
        return records
    list_date = _get_source_list_date("us_ofac", path)
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        reader = csv.reader(f)
        for row in reader:
            if not row:
                continue
            ent_num = row[0].strip()
            name = row[1].strip() if len(row) > 1 else ""
            ent_type = row[2].strip() if len(row) > 2 else ""
            program = row[3].strip() if len(row) > 3 else ""
            remarks = row[11].strip() if len(row) > 11 else ""
            all_text = " ".join([x for x in row if x and x != "-0- "])
            source_url = f"https://sanctionssearch.ofac.treas.gov/Details.aspx?id={ent_num}"
            records.append((
                "us_ofac",
                ent_num,
                name,
                name,
                normalize_text_for_index(all_text),
                source_url,
                list_date
            ))
    return records


def parse_ofac_cons(path: Path) -> List[Tuple[str, str, str, str, str, str, str]]:
    """Parse US OFAC Consolidated XML if present."""
    records = []
    if not path.is_file():
        return records
    list_date = _get_source_list_date("us_ofac", path)
    try:
        from datetime import datetime
        tree = ET.parse(path)
        pub_date_el = tree.getroot().findtext(".//{*}Publish_Date", "") or tree.getroot().findtext(".//Publish_Date", "")
        if pub_date_el:
            try:
                list_date = datetime.strptime(pub_date_el.strip(), "%m/%d/%Y").strftime("%Y-%m-%d")
            except ValueError as exc:
                logger.debug("Could not parse OFAC Publish_Date %r: %s", pub_date_el, exc)
        for entry in tree.getroot().iter():
            tag = entry.tag.split("}")[-1]
            if tag in ["sdnEntry", "consolidatedEntry"]:
                ent_num = entry.findtext(".//{*}uid", "") or entry.findtext(".//uid", "") or entry.findtext("uid", "")
                last_name = entry.findtext(".//{*}lastName", "") or entry.findtext("lastName", "")
                first_name = entry.findtext(".//{*}firstName", "") or entry.findtext("firstName", "")
                primary_name = f"{first_name} {last_name}".strip()
                all_text = " ".join(entry.itertext())
                source_url = f"https://sanctionssearch.ofac.treas.gov/Details.aspx?id={ent_num}"
                records.append((
                    "us_ofac",
                    ent_num,
                    primary_name,
                    primary_name,
                    normalize_text_for_index(all_text),
                    source_url,
                    list_date
                ))
    except Exception as e:
        logger.warning(f"Error parsing OFAC Consolidated XML: {e}")
    return records


def parse_us_csl(path: Path) -> List[Tuple[str, str, str, str, str, str, str]]:
    """Parse US Consolidated Screening List (CSL) CSV."""
    records = []
    if not path.is_file():
        return records
    list_date = _get_source_list_date("us_csl", path)
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        reader = csv.reader(f)
        try:
            headers = next(reader)
        except StopIteration:
            return records
        for row in reader:
            if not row:
                continue
            rec_id = row[0].strip() if len(row) > 0 else ""
            ent_num = row[2].strip() if len(row) > 2 else ""
            name = row[5].strip() if len(row) > 5 else ""
            alt_names = row[22].strip() if len(row) > 22 else ""
            combined_names = f"{name}; {alt_names}" if alt_names else name
            all_text = " ".join(row)
            source_url = "https://www.trade.gov/data-visualization/csl-search"
            effective_id = rec_id or ent_num
            records.append((
                "us_csl",
                effective_id,
                name,
                combined_names,
                normalize_text_for_index(all_text),
                source_url,
                list_date
            ))
    return records


def parse_uk_csl(path: Path) -> List[Tuple[str, str, str, str, str, str, str]]:
    """Parse UK Sanctions List CSV."""
    records = []
    if not path.is_file():
        return records
    list_date = _get_source_list_date("uk_csl", path)
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        line1 = f.readline()
        m = re.search(r"Report Date:\s*([0-3]?\d)-([A-Za-z]{3})-(202\d)", line1)
        if m:
            try:
                from datetime import datetime
                dt = datetime.strptime(f"{m.group(1)}-{m.group(2)}-{m.group(3)}", "%d-%b-%Y")
                list_date = dt.strftime("%Y-%m-%d")
            except ValueError as exc:
                logger.debug("Could not parse UK Report Date header: %s", exc)
        f.seek(0)
        reader = csv.reader(f)
        try:
            next(reader) # metadata row
            headers = next(reader)
        except StopIteration:
            return records
        for row in reader:
            if not row:
                continue
            rec_id = row[1].strip() if len(row) > 1 else ""
            group_id = row[2].strip() if len(row) > 2 else ""
            name = row[4].strip() if len(row) > 4 else ""
            other_names = [row[i].strip() for i in range(5, 10) if len(row) > i and row[i].strip()]
            all_names_list = [name] + other_names
            all_names_str = "; ".join(filter(None, all_names_list))
            all_text = " ".join(row)
            source_url = "https://search-uk-sanctions-list.service.gov.uk/"
            records.append((
                "uk_csl",
                rec_id or group_id,
                name,
                all_names_str,
                normalize_text_for_index(all_text),
                source_url,
                list_date
            ))
    return records


def parse_eu_csl(path: Path) -> List[Tuple[str, str, str, str, str, str, str]]:
    """Parse EU Consolidated Sanctions XML."""
    records = []
    if not path.is_file():
        return records
    list_date = _get_source_list_date("eu_csl", path)
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            chunk = f.read(4096)
            m = re.search(r'generationDate="([^"]+)"', chunk)
            if m:
                list_date = m.group(1)[:10]
    except (ImportError, OSError) as exc:
        logger.debug("Raw indexer raw dir fallback: %s", exc)
    try:
        for event, elem in ET.iterparse(str(path), events=("end",)):
            tag = elem.tag.split("}")[-1]
            if tag == "sanctionEntity":
                logical_id = elem.attrib.get("logicalId", "")
                eu_ref = elem.attrib.get("euReferenceNumber", "")
                names = []
                for name_alias in elem.findall(".//{*}nameAlias"):
                    whole = name_alias.attrib.get("wholeName", "")
                    if whole:
                        names.append(whole)
                primary_name = names[0] if names else ""
                all_names_str = "; ".join(names)
                all_text = " ".join(elem.itertext())
                source_url = "https://www.sanctionsmap.eu/#/main"
                rec_id = logical_id or eu_ref
                records.append((
                    "eu_csl",
                    rec_id,
                    primary_name,
                    all_names_str,
                    normalize_text_for_index(all_text),
                    source_url,
                    list_date
                ))
                elem.clear()
    except Exception as e:
        logger.warning(f"Error parsing EU CSL XML: {e}")
    return records


def parse_un_csl(path: Path) -> List[Tuple[str, str, str, str, str, str, str]]:
    """Parse UN Security Council Consolidated List XML."""
    records = []
    if not path.is_file():
        return records
    list_date = _get_source_list_date("un_csl", path)
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            chunk = f.read(4096)
            m = re.search(r'dateGenerated="([^"]+)"', chunk)
            if m:
                list_date = m.group(1)[:10]
    except (ImportError, OSError) as exc:
        logger.debug("Raw indexer raw dir fallback: %s", exc)
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        for item in root.iter():
            tag = item.tag.split("}")[-1]
            if tag in ["INDIVIDUAL", "ENTITY"]:
                data_id = item.findtext("DATAID", "") or item.findtext(".//DATAID", "")
                first_name = item.findtext("FIRST_NAME", "") or item.findtext(".//FIRST_NAME", "") or ""
                second_name = item.findtext("SECOND_NAME", "") or item.findtext(".//SECOND_NAME", "") or ""
                third_name = item.findtext("THIRD_NAME", "") or item.findtext(".//THIRD_NAME", "") or ""
                fourth_name = item.findtext("FOURTH_NAME", "") or item.findtext(".//FOURTH_NAME", "") or ""
                full_name = " ".join(filter(None, [first_name, second_name, third_name, fourth_name])).strip()
                
                aliases = []
                for alias_node in item.iter():
                    if alias_node.tag.split("}")[-1] in ["INDIVIDUAL_ALIAS", "ENTITY_ALIAS"]:
                        alias_name = alias_node.findtext("ALIAS_NAME", "") or ""
                        if alias_name:
                            aliases.append(alias_name)
                all_names_str = "; ".join([full_name] + aliases) if aliases else full_name
                all_text = " ".join(item.itertext())
                source_url = "https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list"
                records.append((
                    "un_csl",
                    data_id,
                    full_name,
                    all_names_str,
                    normalize_text_for_index(all_text),
                    source_url,
                    list_date
                ))
    except Exception as e:
        logger.warning(f"Error parsing UN CSL XML: {e}")
    return records


def parse_bis_aircraft_records() -> List[Tuple[str, str, str, str, str, str, str]]:
    """Parse BIS Commercial and Private Aircraft in potential violation."""
    records = []
    from modules.aviation.parser import parse_bis_aircraft
    p = _resolve_aviation_file("bis_aircraft.pdf")
    res = parse_bis_aircraft(p)
    list_date = res.get("publication_date") or _get_source_list_date("bis_aircraft", p)
    active = res.get("active", [])
    for row in active:
        owner = row.get("owner_operator", "")
        cur_tail = row.get("current_tail_number", "")
        prev_tail = row.get("previous_tail_number") or ""
        msn = str(row.get("msn", ""))
        ac_type = row.get("aircraft_type", "")
        rec_id = cur_tail or prev_tail or msn
        p_name = f"{owner} ({cur_tail})" if cur_tail else owner
        all_names = f"{owner}; {cur_tail}; {prev_tail}; MSN {msn}; {ac_type}"
        all_text = f"Owner: {owner} Country: {row.get('country')} Current Tail: {cur_tail} Previous Tail: {prev_tail} MSN: {msn} Type: {ac_type}"
        source_url = "https://www.bis.gov/media/documents/2025.10.10-current-bis-list-commercial-private-aircraft-potential-violation-export-administration"
        records.append((
            "bis_aircraft",
            rec_id,
            p_name,
            all_names,
            normalize_text_for_index(all_text),
            source_url,
            list_date
        ))
    return records


def parse_eu_air_safety_records() -> List[Tuple[str, str, str, str, str, str, str]]:
    """Parse EU Air Safety List banned carriers."""
    records = []
    from modules.aviation.parser import parse_eu_air_safety_list
    p = _resolve_aviation_file("eu_air_safety_list.pdf")
    res = parse_eu_air_safety_list(p)
    list_date = res.get("publication_date") or _get_source_list_date("eu_air_safety_list", p)
    for row in res.get("annex_a", []):
        airline = row.get("airline", "")
        aoc = row.get("aoc_number", "")
        icao = row.get("icao_code", "")
        state = row.get("state", "")
        all_text = f"Airline: {airline} AOC: {aoc} ICAO: {icao} State: {state} Annex A Banned"
        records.append((
            "eu_air_safety_list",
            aoc or airline,
            airline,
            f"{airline}; {icao}",
            normalize_text_for_index(all_text),
            "https://transport.ec.europa.eu/transport-themes/eu-air-safety-list_en",
            list_date
        ))
    for row in res.get("annex_b", []):
        airline = row.get("airline", "")
        state = row.get("state", "")
        restrictions = row.get("restricted_aircraft", "")
        all_text = f"Airline: {airline} State: {state} Restrictions: {restrictions} Annex B"
        records.append((
            "eu_air_safety_list",
            airline,
            airline,
            airline,
            normalize_text_for_index(all_text),
            "https://transport.ec.europa.eu/transport-themes/eu-air-safety-list_en",
            list_date
        ))
    return records


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hash of a file."""
    if not path.is_file():
        return ""
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def parse_faa_iasa_records() -> List[Tuple[str, str, str, str, str, str, str]]:
    """Parse FAA IASA Category 2 countries."""
    records = []
    from modules.aviation.parser import parse_faa_iasa
    p = _resolve_aviation_file("faa_iasa.pdf")
    res = parse_faa_iasa(p)
    list_date = res.get("publication_date") or _get_source_list_date("faa_iasa", p)
    for row in res.get("countries", []):
        country = row.get("country", "")
        cat = row.get("category", "")
        all_text = f"Country: {country} FAA IASA Category: {cat} Non-compliant with ICAO standards"
        records.append((
            "faa_iasa",
            country,
            country,
            country,
            normalize_text_for_index(all_text),
            "https://www.faa.gov/about/initiatives/iasa/iasa-program-results",
            list_date
        ))
    return records


def parse_india_records() -> List[Tuple[str, str, str, str, str, str, str]]:
    """Parse India MHA First Schedule, Fourth Schedule, and Unlawful Associations."""
    records = []
    from modules.india.parser import parse_first_schedule, parse_fourth_schedule, parse_unlawful_associations
    
    # 1. First Schedule
    fs = parse_first_schedule()
    fs_date = fs.get("publication_date") or _get_source_list_date("in_mha_first_schedule")
    for ent in fs.get("entities", []):
        eid = ent.get("id", "")
        name = ent.get("name", "")
        aliases = ent.get("aliases", [])
        parent = ent.get("parent_organization") or ""
        all_names = "; ".join([name] + aliases)
        all_text = f"ID: {eid} Name: {name} Aliases: {' '.join(aliases)} Parent: {parent} Schedule: First Schedule Terrorist Organisations"
        records.append((
            "in_mha_first_schedule",
            eid,
            name,
            all_names,
            normalize_text_for_index(all_text),
            ent.get("source_url") or "https://www.mha.gov.in/files/documents/List46TerroristOrganisationsWebsite.pdf",
            fs_date
        ))
        
    # 2. Fourth Schedule
    f4 = parse_fourth_schedule()
    f4_date = f4.get("publication_date") or _get_source_list_date("in_mha_fourth_schedule")
    for ent in f4.get("entities", []):
        eid = ent.get("id", "")
        name = ent.get("name", "")
        aliases = ent.get("aliases", [])
        all_names = "; ".join([name] + aliases)
        all_text = f"ID: {eid} Name: {name} Aliases: {' '.join(aliases)} Fourth Schedule Individual Terrorists"
        records.append((
            "in_mha_fourth_schedule",
            eid,
            name,
            all_names,
            normalize_text_for_index(all_text),
            ent.get("source_url") or "https://www.mha.gov.in/individuals-terrorists-fourth-schedule-unlawful-activities-prevention-act",
            f4_date
        ))

    # 3. Unlawful Associations (all pages)
    ua = parse_unlawful_associations()
    ua_date = ua.get("publication_date") or _get_source_list_date("in_mha_unlawful_assoc")
    for ent in ua.get("entities", []):
        eid = ent.get("id", "")
        name = ent.get("name", "")
        aliases = ent.get("aliases", [])
        all_names = "; ".join([name] + aliases)
        all_text = f"ID: {eid} Name: {name} Aliases: {' '.join(aliases)} Unlawful Associations Section 3 UAPA"
        records.append((
            "in_mha_unlawful_assoc",
            eid,
            name,
            all_names,
            normalize_text_for_index(all_text),
            ent.get("source_url") or "https://www.mha.gov.in/unlawful-associations-section3-unlawful-activities-prevention-act-1967",
            ua_date
        ))
    return records


def parse_fatf_records() -> List[Tuple[str, str, str, str, str, str, str]]:
    """Parse FATF Jurisdictions under Call for Action / Increased Monitoring."""
    records = []
    from modules.fatf.client import BLACK_LIST, GREY_LIST, FATF_STATEMENT_DATE
    seen = set()
    for raw_k, cname in BLACK_LIST.items():
        if cname not in seen:
            seen.add(cname)
            all_text = f"Country: {cname} FATF High-Risk Jurisdictions subject to a Call for Action (Black list)"
            records.append((
                "fatf_jurisdictions",
                cname,
                cname,
                cname,
                normalize_text_for_index(all_text),
                "https://www.fatf-gafi.org/en/topics/high-risk-and-other-monitored-jurisdictions.html",
                FATF_STATEMENT_DATE
            ))
    for raw_k, cname in GREY_LIST.items():
        if cname not in seen:
            seen.add(cname)
            all_text = f"Country: {cname} FATF Jurisdictions under Increased Monitoring (Grey list)"
            records.append((
                "fatf_jurisdictions",
                cname,
                cname,
                cname,
                normalize_text_for_index(all_text),
                "https://www.fatf-gafi.org/en/topics/high-risk-and-other-monitored-jurisdictions.html",
                FATF_STATEMENT_DATE
            ))
    return records


def _get_parser_specs() -> List[Tuple[str, str, Callable]]:
    return [
        ("us_ofac", "data/raw/us_ofac_sdn.csv", lambda: parse_ofac_sdn(RAW_DIR / "us_ofac_sdn.csv") + parse_ofac_cons(RAW_DIR / "us_ofac_cons.xml")),
        ("us_csl", "data/raw/us_csl.csv", lambda: parse_us_csl(RAW_DIR / "us_csl.csv")),
        ("uk_csl", "data/raw/uk_csl.csv", lambda: parse_uk_csl(RAW_DIR / "uk_csl.csv")),
        ("eu_csl", "data/raw/eu_csl.xml", lambda: parse_eu_csl(RAW_DIR / "eu_csl.xml")),
        ("un_csl", "data/raw/un_csl.xml", lambda: parse_un_csl(RAW_DIR / "un_csl.xml")),
        ("bis_aircraft", "data/aviation/bis_aircraft.pdf", parse_bis_aircraft_records),
        ("eu_air_safety_list", "data/aviation/eu_air_safety_list.pdf", parse_eu_air_safety_records),
        ("faa_iasa", "data/aviation/faa_iasa.pdf", parse_faa_iasa_records),
        ("in_mha_first_schedule", "data/india/first_schedule.pdf", lambda: [r for r in parse_india_records() if r[0] == "in_mha_first_schedule"]),
        ("in_mha_fourth_schedule", "data/india/individuals_all.json", lambda: [r for r in parse_india_records() if r[0] == "in_mha_fourth_schedule"]),
        ("in_mha_unlawful_assoc", "data/india/unlawful_associations_all_pages.html", lambda: [r for r in parse_india_records() if r[0] == "in_mha_unlawful_assoc"]),
        ("fatf_jurisdictions", "config/fatf.json", parse_fatf_records),
    ]


def _resolve_spec_path(file_path_str: str) -> Path:
    p = Path(file_path_str)
    if "data/raw" in file_path_str:
        return RAW_DIR / p.name
    if "data/aviation" in file_path_str:
        return _resolve_aviation_file(p.name)
    return PROJECT_ROOT / p


def rebuild_source_raw_index(source_id: str, db_path: Path = INDEX_DB_PATH) -> Dict[str, Any]:
    """Rebuild FTS5 rows for a single changed source without touching other sources."""
    specs = {s_id: (fp, fn) for s_id, fp, fn in _get_parser_specs()}
    if source_id not in specs:
        return {"status": "UNKNOWN_SOURCE", "count": 0}
    file_path_str, parse_fn = specs[source_id]
    p = _resolve_spec_path(file_path_str)
    file_hash = compute_file_sha256(p)

    con = get_connection(db_path)
    ensure_db(con)
    cur = con.cursor()
    cur.execute("DELETE FROM raw_index WHERE source = ?", (source_id,))
    cur.execute("DELETE FROM source_meta WHERE source = ?", (source_id,))

    from datetime import datetime, timezone
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        records = parse_fn()
        count = len(records)
        if count > 0:
            list_date = records[0][6] if len(records[0]) > 6 else "Not stated by publisher"
            cur.executemany(
                "INSERT INTO raw_index(source, record_id, primary_name, all_names, all_text, source_url, list_date) VALUES (?, ?, ?, ?, ?, ?, ?)",
                records
            )
            cur.execute(
                "INSERT INTO source_meta VALUES (?, ?, ?, ?, ?, ?, ?)",
                (source_id, "OK", count, list_date, file_path_str, file_hash, now_iso)
            )
            stat = {"status": "OK", "count": count, "hash": file_hash, "list_date": list_date}
        else:
            cur.execute(
                "INSERT INTO source_meta VALUES (?, ?, ?, ?, ?, ?, ?)",
                (source_id, "EMPTY", 0, "", file_path_str, file_hash, now_iso)
            )
            stat = {"status": "EMPTY", "count": 0, "hash": file_hash}
    except Exception as e:
        logger.error(f"Error indexing source {source_id}: {e}")
        cur.execute(
            "INSERT INTO source_meta VALUES (?, ?, ?, ?, ?, ?, ?)",
            (source_id, "FAILED", 0, "", file_path_str, file_hash, now_iso)
        )
        stat = {"status": "FAILED", "count": 0, "hash": file_hash}

    con.commit()
    con.close()
    return stat


def build_full_raw_index(
    db_path: Path = INDEX_DB_PATH,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Build or incrementally update the SQLite FTS5 database from raw files.
    When force=False, skips sources whose file_hash in source_meta is unchanged.
    """
    con = get_connection(db_path)
    if force:
        init_db(con)
    else:
        ensure_db(con)
    cur = con.cursor()

    existing_meta: Dict[str, Tuple[str, int, str, str]] = {}
    if not force:
        for row in cur.execute("SELECT source, status, record_count, list_date, file_hash FROM source_meta").fetchall():
            existing_meta[row[0]] = (row[1], row[2], row[3], row[4])

    source_stats = {}
    parsers = _get_parser_specs()

    total_records = 0
    from datetime import datetime, timezone
    now_iso = datetime.now(timezone.utc).isoformat()

    for idx, (src_id, file_path_str, parse_fn) in enumerate(parsers):
        if progress_callback:
            progress_callback(idx, len(parsers), src_id)
        p = _resolve_spec_path(file_path_str)
        file_hash = compute_file_sha256(p)

        prev = existing_meta.get(src_id)
        if not force and prev and prev[0] == "OK" and prev[3] and prev[3] == file_hash:
            source_stats[src_id] = {"status": "OK", "count": prev[1], "hash": file_hash, "list_date": prev[2]}
            total_records += prev[1]
            continue

        cur.execute("DELETE FROM raw_index WHERE source = ?", (src_id,))
        cur.execute("DELETE FROM source_meta WHERE source = ?", (src_id,))

        if not p.is_file() and "data/raw" in file_path_str:
            cur.execute(
                "INSERT INTO source_meta VALUES (?, ?, ?, ?, ?, ?, ?)",
                (src_id, "MISSING", 0, "UNKNOWN", file_path_str, "", now_iso)
            )
            source_stats[src_id] = {"status": "MISSING", "count": 0, "hash": ""}
            continue

        try:
            records = parse_fn()
            count = len(records)
            if count > 0:
                list_date = records[0][6] if len(records[0]) > 6 else "Not stated by publisher"
                cur.executemany(
                    "INSERT INTO raw_index(source, record_id, primary_name, all_names, all_text, source_url, list_date) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    records
                )
                cur.execute(
                    "INSERT INTO source_meta VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (src_id, "OK", count, list_date, file_path_str, file_hash, now_iso)
                )
                source_stats[src_id] = {"status": "OK", "count": count, "hash": file_hash, "list_date": list_date}
                total_records += count
            else:
                cur.execute(
                    "INSERT INTO source_meta VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (src_id, "EMPTY", 0, "", file_path_str, file_hash, now_iso)
                )
                source_stats[src_id] = {"status": "EMPTY", "count": 0, "hash": file_hash}
        except Exception as e:
            logger.error(f"Error indexing source {src_id}: {e}")
            cur.execute(
                "INSERT INTO source_meta VALUES (?, ?, ?, ?, ?, ?, ?)",
                (src_id, "FAILED", 0, "", file_path_str, file_hash, now_iso)
            )
            source_stats[src_id] = {"status": "FAILED", "count": 0, "hash": file_hash}

    con.commit()
    con.close()
    return {"total_records": total_records, "sources": source_stats}


if __name__ == "__main__":
    import time
    start = time.time()
    res = build_full_raw_index()
    duration = time.time() - start
    print(f"Index built in {duration:.2f}s:")
    print(f"Total records: {res['total_records']}")
    for s, data in res["sources"].items():
        print(f"  - {s}: {data['status']} ({data['count']} records)")
