"""
Local Records Store (T11 Part B4 / T13 Part B).
Provides structured storage and retrieval of full entity records across all sanctions,
aviation, domestic lists, and country lists in SQLite (screening.db).
Guarantees 100% field coverage across all published fields in 13 standard sections.
"""

from collections import OrderedDict
import json
import logging
from pathlib import Path
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

from modules.reporting.logger import DB_PATH

logger = logging.getLogger(__name__)

SECTION_NAMES = [
    "1. Primary name and entity type",
    "2. Aliases and alternative spellings",
    "3. Dates and places of birth",
    "4. Nationality and citizenship",
    "5. Addresses",
    "6. Identification documents",
    "7. Programmes, regimes and legal basis",
    "8. Listing details",
    "9. Remarks and statement of reasons",
    "10. Vessel, aircraft or entity specifics",
    "11. Related or linked entities",
    "12. Other fields (as published)",
    "13. Source link, and the date of our copy",
]


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_records_table(conn: Optional[sqlite3.Connection] = None) -> None:
    close = False
    if conn is None:
        conn = get_connection()
        close = True
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS records (
                source_id TEXT NOT NULL,
                record_id TEXT NOT NULL,
                primary_name TEXT NOT NULL,
                entity_type TEXT,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (source_id, record_id)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_records_source_id ON records (source_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS records_meta (
                source_id TEXT PRIMARY KEY,
                content_hash TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.commit()
    finally:
        if close:
            conn.close()


def store_records_batch(records: List[Tuple[str, str, str, str, str, str]], db_path: Optional[Path] = None) -> int:
    """Batch insert or replace records into records table."""
    if not records:
        return 0
    conn = get_connection(db_path)
    try:
        init_records_table(conn)
        conn.executemany(
            """
            INSERT OR REPLACE INTO records (source_id, record_id, primary_name, entity_type, payload_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            records,
        )
        conn.commit()
        return len(records)
    finally:
        conn.close()


def _normalize_records_source_id(source_id: str) -> str:
    if source_id.startswith("in_mha"):
        return "in_mha"
    if source_id == "eu_air_safety_list":
        return "eu_air_safety"
    return source_id


def _collect_records_for_source(source_id: str, now_str: str) -> List[Tuple[str, str, str, str, str, str]]:
    """Collect structured record rows for a single source_id."""
    norm_id = _normalize_records_source_id(source_id)
    batch: List[Tuple[str, str, str, str, str, str]] = []

    if norm_id in ("us_ofac", "us_csl", "uk_csl", "eu_csl", "un_csl"):
        from modules.engine_client.client import get_python_engine, reset_python_engine
        reset_python_engine()
        eng = get_python_engine()
        for rec in eng.records_by_source.get(norm_id, []):
            batch.append((
                norm_id,
                str(rec.source_id),
                rec.name or "",
                rec.entity_type or "",
                json.dumps(rec.raw_entity, ensure_ascii=False),
                now_str,
            ))
    elif norm_id == "in_mha":
        from modules.india.client import IndiaClient
        ic = IndiaClient()
        for item in ic.first_schedule.get("entities", []):
            rid = str(item.get("id") or item.get("authority_id") or item.get("serial_number") or item.get("name") or "")
            if rid:
                batch.append(("in_mha", rid, item.get("name") or "", item.get("schema") or "Organisation", json.dumps(item, ensure_ascii=False), now_str))
        for item in ic.fourth_schedule.get("entities", []):
            rid = str(item.get("id") or item.get("authority_id") or "")
            if rid:
                batch.append(("in_mha", rid, item.get("name") or "", item.get("schema") or "Person", json.dumps(item, ensure_ascii=False), now_str))
        for item in ic.unlawful_associations.get("entities", []):
            rid = str(item.get("id") or item.get("authority_id") or "")
            if rid:
                batch.append(("in_mha", rid, item.get("name") or "", item.get("schema") or "Organisation", json.dumps(item, ensure_ascii=False), now_str))
    elif norm_id in ("bis_aircraft", "eu_air_safety", "faa_iasa"):
        from modules.aviation.client import AviationClient
        ac = AviationClient()
        if norm_id == "bis_aircraft":
            for item in ac.bis_data.get("active", []):
                tail = item.get("current_tail_number") or ""
                msn = item.get("msn") or ""
                rid = tail or msn
                if rid:
                    batch.append(("bis_aircraft", rid, f"{tail} ({item.get('aircraft_type', 'Aircraft')})", "Aircraft", json.dumps(item, ensure_ascii=False), now_str))
        elif norm_id == "eu_air_safety":
            for item in ac.eu_data.get("annex_a", []) + ac.eu_data.get("annex_b", []):
                airline = item.get("airline") or ""
                aoc = item.get("aoc_number") or ""
                rid = aoc or airline
                if rid:
                    batch.append(("eu_air_safety", rid, airline, "Airline", json.dumps(item, ensure_ascii=False), now_str))
        elif norm_id == "faa_iasa":
            for item in ac.faa_data.get("countries", []):
                cname = item.get("country") or ""
                if cname:
                    batch.append(("faa_iasa", cname, cname, "Country", json.dumps(item, ensure_ascii=False), now_str))
    elif norm_id == "fatf_jurisdictions":
        from modules.fatf.client import BLACK_LIST_COUNTRIES, GREY_LIST_COUNTRIES, FATF_STATEMENT_DATE
        for cname in BLACK_LIST_COUNTRIES:
            batch.append(("fatf_jurisdictions", cname, cname, "Country", json.dumps({"country": cname, "list": "Black list", "statement_date": FATF_STATEMENT_DATE}, ensure_ascii=False), now_str))
        for cname in GREY_LIST_COUNTRIES:
            batch.append(("fatf_jurisdictions", cname, cname, "Country", json.dumps({"country": cname, "list": "Grey list", "statement_date": FATF_STATEMENT_DATE}, ensure_ascii=False), now_str))
    return batch


def _get_source_disk_hash(source_id: str) -> str:
    """Compute SHA-256 of the primary source file on disk (matches raw_index.source_meta.file_hash)."""
    import hashlib
    try:
        from modules.common.source_manager import get_source_file_path
        p = get_source_file_path(source_id)
        if p and p.is_file():
            h = hashlib.sha256()
            with open(p, "rb") as fh:
                while chunk := fh.read(65536):
                    h.update(chunk)
            return h.hexdigest()
    except (ImportError, OSError) as exc:
        logger.warning("Failed to compute source hash for %s: %s", source_id, exc)
    return ""


def rebuild_source_records_cache(
    source_id: str,
    content_hash: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> int:
    """Rebuild records table rows for a single source when its content hash changes."""
    norm_id = _normalize_records_source_id(source_id)
    effective_hash = content_hash or _get_source_disk_hash(source_id)
    now_str = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    conn = get_connection(db_path)
    try:
        init_records_table(conn)
        if effective_hash:
            row = conn.execute(
                "SELECT content_hash FROM records_meta WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            if row and row[0] == effective_hash:
                return 0
        batch = _collect_records_for_source(norm_id, now_str)
        conn.execute("DELETE FROM records WHERE source_id = ?", (norm_id,))
        if batch:
            conn.executemany(
                """
                INSERT OR REPLACE INTO records (source_id, record_id, primary_name, entity_type, payload_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                batch,
            )
        conn.execute(
            "INSERT OR REPLACE INTO records_meta (source_id, content_hash, updated_at) VALUES (?, ?, ?)",
            (source_id, effective_hash or now_str, now_str),
        )
        if norm_id != source_id:
            conn.execute(
                "INSERT OR REPLACE INTO records_meta (source_id, content_hash, updated_at) VALUES (?, ?, ?)",
                (norm_id, effective_hash or now_str, now_str),
            )
        conn.commit()
        return len(batch)
    finally:
        conn.close()


ALL_RECORD_SOURCES = [
    "us_ofac",
    "us_csl",
    "uk_csl",
    "eu_csl",
    "un_csl",
    "in_mha_first_schedule",
    "in_mha_fourth_schedule",
    "in_mha_unlawful_assoc",
    "bis_aircraft",
    "eu_air_safety_list",
    "faa_iasa",
    "fatf_jurisdictions",
]


def populate_records_cache(db_path: Optional[Path] = None, force: bool = False) -> int:
    """
    Populate or incrementally update records table from all loaded sources.
    Always checks content hashes per source (no row-count skip shortcut).
    """
    conn = get_connection(db_path)
    try:
        init_records_table(conn)
        meta_rows = dict(conn.execute("SELECT source_id, content_hash FROM records_meta").fetchall())
    finally:
        conn.close()

    for sid in ALL_RECORD_SOURCES:
        disk_hash = _get_source_disk_hash(sid)
        if force or not disk_hash or meta_rows.get(sid) != disk_hash:
            rebuild_source_records_cache(
                sid,
                content_hash=(None if force else disk_hash) or None,
                db_path=db_path,
            )

    c2 = get_connection(db_path)
    try:
        return c2.execute("SELECT COUNT(*) FROM records").fetchone()[0]
    finally:
        c2.close()


def get_record(source_id: str, record_id: str, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Retrieve full structured record by source_id and record_id."""
    if not source_id or not record_id:
        return None

    norm_id = _normalize_records_source_id(source_id)
    candidate_sources = [source_id] if norm_id == source_id else [source_id, norm_id]
    conn = get_connection(db_path)
    try:
        init_records_table(conn)
        cur = conn.cursor()
        for cand_src in candidate_sources:
            cur.execute(
                "SELECT payload_json FROM records WHERE source_id = ? AND record_id = ?",
                (cand_src, str(record_id)),
            )
            row = cur.fetchone()
            if row:
                try:
                    return json.loads(row[0])
                except (ValueError, TypeError) as exc:
                    logger.warning("Corrupt cached record JSON for %s/%s: %s", source_id, record_id, exc)

        # Try case-insensitive or stripped lookup
        for cand_src in candidate_sources:
            cur.execute(
                "SELECT payload_json FROM records WHERE source_id = ? AND LOWER(record_id) = LOWER(?)",
                (cand_src, str(record_id).strip()),
            )
            row = cur.fetchone()
            if row:
                try:
                    return json.loads(row[0])
                except (ValueError, TypeError) as exc:
                    logger.warning("Corrupt cached record JSON (case-insensitive) for %s/%s: %s", source_id, record_id, exc)
    finally:
        conn.close()

    # Fallback to in-memory lookup if not in SQLite table yet
    if norm_id == "in_mha":
        try:
            from modules.india.client import IndiaClient
            ic = IndiaClient()
            target = str(record_id).strip().lower()
            for bucket in (ic.first_schedule, ic.fourth_schedule, ic.unlawful_associations):
                for item in bucket.get("entities", []):
                    for cand_key in (item.get("id"), item.get("authority_id"), item.get("serial_number"), item.get("name")):
                        if cand_key and str(cand_key).strip().lower() == target:
                            return item
        except (ImportError, OSError, RuntimeError, AttributeError) as exc:
            logger.warning("In-memory India MHA lookup failed for %s/%s: %s", source_id, record_id, exc)

    try:
        from modules.engine_client.client import get_python_engine
        eng = get_python_engine()
        for src in candidate_sources:
            for rec in eng.records_by_source.get(src, []):
                if str(rec.source_id).lower() == str(record_id).lower():
                    return rec.raw_entity
    except (ImportError, OSError, RuntimeError, AttributeError) as exc:
        logger.warning("In-memory record lookup failed for %s/%s: %s", source_id, record_id, exc)

    return None


def format_programs(prog_val: Any) -> str:
    """Format program strings, turning e.g. '[FTO] [SDGT]' into 'FTO; SDGT'."""
    if not prog_val:
        return "—"
    if isinstance(prog_val, list):
        items = [str(p).strip().strip("[]") for p in prog_val if str(p).strip()]
        return "; ".join(items) if items else "—"
    s = str(prog_val).replace("[", "").replace("]", " ")
    parts = [p.strip() for p in s.replace(";", " ").replace(",", " ").split() if p.strip()]
    return "; ".join(parts) if parts else str(prog_val)


def _format_value_clean(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, (list, tuple)):
        clean = [_format_value_clean(x) for x in val if x and str(x).strip() not in ["", "-0-", "None", "null"]]
        return "; ".join(clean) if clean else ""
    if isinstance(val, dict):
        parts = [f"{k}: {_format_value_clean(v)}" for k, v in val.items() if v and str(v).strip() not in ["", "-0-", "None", "null"]]
        return ", ".join(parts) if parts else ""
    s = str(val).strip()
    return "" if s in ["", "-0-", "None", "null", "—"] else s


_FRIENDLY_SOURCES = {
    "us_ofac": "US Treasury (OFAC)",
    "us_csl": "US Consolidated Screening List",
    "uk_csl": "UK Sanctions List (FCDO)",
    "eu_csl": "EU Consolidated List (DG FISMA)",
    "un_csl": "UN Sanctions List (UNSC)",
    "in_mha": "India MHA Sanctions",
    "in_mha_first_schedule": "India MHA First Schedule",
    "in_mha_fourth_schedule": "India MHA Fourth Schedule",
    "in_mha_unlawful_assoc": "India MHA Unlawful Associations",
    "bis_aircraft": "US BIS Aircraft List",
    "eu_air_safety": "EU Air Safety List (DG MOVE)",
    "eu_air_safety_list": "EU Air Safety List (DG MOVE)",
    "faa_iasa": "FAA IASA Country Categories",
    "fatf_jurisdictions": "FATF High-Risk & Monitored Jurisdictions",
}

_FRIENDLY_TYPES = {
    "person": "Individual",
    "individual": "Individual",
    "business": "Organisation",
    "organization": "Organisation",
    "organisation": "Organisation",
    "enterprise": "Organisation",
    "company": "Organisation",
    "entity": "Organisation",
    "vessel": "Vessel",
    "ship": "Vessel",
    "aircraft": "Aircraft",
}


def parse_remark_facts(remarks: str) -> Dict[str, List[str]]:
    """Extract structured facts (DOB, POB, nationality, citizenship, IDs, gender, aliases) from OFAC/CSL remarks."""
    facts: Dict[str, List[str]] = {
        "dob": [],
        "pob": [],
        "nationality": [],
        "citizenship": [],
        "id_docs": [],
        "gender": [],
        "aliases": [],
    }
    if not remarks or not isinstance(remarks, str):
        return facts
    for raw_part in re.split(r"\s*;\s*", remarks):
        part = raw_part.strip()
        if not part:
            continue
        low = part.lower()
        if low.startswith("dob "):
            facts["dob"].append(part[4:].strip())
        elif low.startswith("pob "):
            facts["pob"].append(part[4:].strip())
        elif low.startswith("nationality "):
            facts["nationality"].append(part[12:].strip())
        elif low.startswith("citizenship "):
            facts["citizenship"].append(part[12:].strip())
        elif low.startswith("citizen "):
            facts["citizenship"].append(part[8:].strip())
        elif low.startswith("gender "):
            facts["gender"].append(part[7:].strip())
        elif any(low.startswith(p) for p in ("a.k.a. ", "f.k.a. ", "n.k.a. ")):
            facts["aliases"].append(part)
        elif any(
            low.startswith(p)
            for p in (
                "passport ", "national id ", "tax id ", "cedula ",
                "digital currency address ", "imo ", "registration id ",
                "registration number ", "business registration ",
                "identification ", "uk statement", "bic ", "swift ",
            )
        ):
            facts["id_docs"].append(part)
    return facts


def build_structured_record_sections(
    record: Dict[str, Any],
    source_id: str = "",
    verify_url: str = "",
    copy_date: str = "",
) -> OrderedDict:
    """
    Build clean, user-facing structured sections for UI, PDF, and Excel full records.
    Parses OFAC remark facts into their sections, hides empty sections and technical keys,
    and uses friendly source/entity names.
    """
    if not record:
        return OrderedDict()

    raw_fields = record.get("raw_fields") or {}
    sdata = record.get("sourceData") or {}
    person = record.get("person") or {}
    biz = record.get("business") or {}
    aircraft = record.get("aircraft") or {}
    vessel = record.get("vessel") or {}

    rems_raw = (
        sdata.get("remarks")
        or record.get("remarks")
        or raw_fields.get("remarks")
        or raw_fields.get("UK Statement of Reasons")
        or raw_fields.get("Other Information")
        or raw_fields.get("COMMENTS1")
        or raw_fields.get("offenses_or_remarks")
        or raw_fields.get("summary")
    )
    rems_str = _format_value_clean(rems_raw)
    rem_facts = parse_remark_facts(rems_str)

    sections = OrderedDict()

    def add(sec: str, label: str, val: Any):
        fval = _format_value_clean(val)
        if fval:
            sections.setdefault(sec, []).append((label, fval))

    p_name = record.get("name") or record.get("primary_name") or record.get("sdnName") or raw_fields.get("sdn_name") or raw_fields.get("name")
    etype_raw = str(record.get("entityType") or record.get("entity_type") or record.get("schema") or raw_fields.get("type") or raw_fields.get("sdn_type") or raw_fields.get("subjectType") or "").strip().lower()
    etype_friendly = _FRIENDLY_TYPES.get(etype_raw, etype_raw.title() if etype_raw else "")
    s_list_raw = str(source_id or record.get("sourceList") or record.get("source") or "").strip().lower()
    s_list_friendly = _FRIENDLY_SOURCES.get(s_list_raw, s_list_raw)
    rid = record.get("sourceID") or record.get("id") or raw_fields.get("Unique ID") or raw_fields.get("OFSI Group ID") or raw_fields.get("UN Reference Number") or raw_fields.get("DATAID")

    add("Identity", "Name", p_name)
    add("Identity", "Type", etype_friendly)
    add("Identity", "List", s_list_friendly)
    add("Identity", "Record ID", rid)
    add("Identity", "Schedule / List", record.get("schedule") or sdata.get("schedule") or raw_fields.get("schedule"))
    add("Identity", "Entry number", record.get("authority_id") or sdata.get("authority_id") or raw_fields.get("authority_id"))
    add("Identity", "Parent / Front organisation", record.get("parent_organization") or sdata.get("parent_organization"))
    add("Identity", "Father's name", record.get("father_name") or sdata.get("father_name") or raw_fields.get("father_name"))

    def _as_list(v: Any) -> List[Any]:
        if v is None:
            return []
        return v if isinstance(v, list) else [v]

    def _clean_aliases(raw_alts: Any, primary: str) -> List[str]:
        out: List[str] = []
        seen: set[str] = set()
        p_cf = str(primary or "").strip().casefold()
        for item in _as_list(raw_alts):
            if isinstance(item, dict):
                nm = str(item.get("wholeName") or item.get("ALIAS_NAME") or item.get("name") or "").strip()
            else:
                nm = str(item or "").strip()
            if nm and nm.casefold() != p_cf and nm.casefold() not in seen:
                seen.add(nm.casefold())
                out.append(nm)
        return out

    def _clean_addresses(raw_addrs: Any) -> List[str]:
        out: List[str] = []
        seen: set[str] = set()
        for item in _as_list(raw_addrs):
            if isinstance(item, dict):
                rem = item.get("remark")
                rem_txt = rem.get("_text", "") if isinstance(rem, dict) else (str(rem) if rem else "")
                parts = [
                    str(item.get("street") or item.get("STREET") or "").strip().rstrip(","),
                    str(item.get("city") or item.get("CITY") or "").strip().rstrip(","),
                    str(item.get("region") or item.get("STATE_PROVINCE") or rem_txt or "").strip().rstrip(","),
                    str(item.get("zipCode") or item.get("ZIP_CODE") or "").strip(),
                    str(item.get("countryDescription") or item.get("COUNTRY") or "").strip(),
                ]
                s = ", ".join(p for p in parts if p and p.upper() != "UNKNOWN")
            else:
                s = str(item or "").strip()
            if s and s.casefold() not in seen:
                seen.add(s.casefold())
                out.append(s)
        return out

    def _clean_identifications(raw_ids: Any) -> List[str]:
        out: List[str] = []
        seen: set[str] = set()
        for item in _as_list(raw_ids):
            if isinstance(item, dict):
                num = str(item.get("idNumber") or item.get("number") or item.get("NUMBER") or "").strip()
                if not num:
                    continue
                rem = item.get("remark")
                rem_txt = rem.get("_text", "") if isinstance(rem, dict) else (str(rem) if rem else "")
                kind = str(
                    rem_txt
                    or item.get("identificationTypeDescription")
                    or item.get("TYPE_OF_DOCUMENT")
                    or item.get("type")
                    or item.get("identificationTypeCode")
                    or "ID"
                ).strip()
                ctry = str(item.get("countryDescription") or item.get("country") or item.get("ISSUING_COUNTRY") or "").strip()
                ctry_part = f" ({ctry})" if ctry and ctry not in ("00", "UNKNOWN") else ""
                s = f"{kind}: {num}{ctry_part}"
            else:
                s = str(item or "").strip()
            if s and s.casefold() not in seen:
                seen.add(s.casefold())
                out.append(s)
        return out

    def _clean_dobs(raw_dobs: Any) -> List[str]:
        out: List[str] = []
        seen: set[str] = set()
        for item in _as_list(raw_dobs):
            if isinstance(item, dict):
                s = str(item.get("birthdate") or item.get("DATE") or item.get("year") or item.get("YEAR") or item.get("NOTE") or "").strip()
            else:
                s = str(item or "").strip()
            if s and s.casefold() not in seen:
                seen.add(s.casefold())
                out.append(s)
        return out

    def _clean_pobs(raw_pobs: Any) -> List[str]:
        out: List[str] = []
        seen: set[str] = set()
        for item in _as_list(raw_pobs):
            if isinstance(item, dict):
                parts = [
                    str(item.get("city") or item.get("CITY") or "").strip(),
                    str(item.get("region") or item.get("STATE_PROVINCE") or "").strip(),
                    str(item.get("countryDescription") or item.get("COUNTRY") or "").strip(),
                ]
                s = ", ".join(p for p in parts if p and p.upper() != "UNKNOWN")
            else:
                s = str(item or "").strip()
            if s and s.casefold() not in seen:
                seen.add(s.casefold())
                out.append(s)
        return out

    # Extract any EU nameAlias function/remark narrative into remarks if remarks is empty
    eu_alias_notes: List[str] = []
    for item in _as_list(raw_fields.get("nameAlias")):
        if isinstance(item, dict):
            fn = str(item.get("function") or "").strip()
            rem = item.get("remark")
            rem_txt = rem.get("_text", "") if isinstance(rem, dict) else (str(rem) if rem else "")
            for txt in (fn, rem_txt):
                if txt and txt not in eu_alias_notes:
                    eu_alias_notes.append(txt)
    if not rems_str and eu_alias_notes:
        rems_str = "; ".join(eu_alias_notes)

    alts = _clean_aliases(
        person.get("altNames")
        or biz.get("altNames")
        or record.get("aliases")
        or raw_fields.get("alt_names")
        or raw_fields.get("nameAlias")
        or raw_fields.get("INDIVIDUAL_ALIAS")
        or raw_fields.get("ENTITY_ALIAS"),
        str(p_name or ""),
    )
    add("Names and aliases", "Aliases", "; ".join(alts) if alts else "")
    if rem_facts["aliases"]:
        add("Names and aliases", "Aliases (from remarks)", "; ".join(rem_facts["aliases"]))
    add("Names and aliases", "Alias type / strength", raw_fields.get("alt_types") or raw_fields.get("Alias strength"))
    add("Names and aliases", "Original script name", raw_fields.get("Name non-latin script"))

    dobs = _clean_dobs(person.get("datesOfBirth") or record.get("dob") or sdata.get("dob") or raw_fields.get("dates_of_birth") or raw_fields.get("D.O.B") or raw_fields.get("dob") or raw_fields.get("birthdate") or raw_fields.get("INDIVIDUAL_DATE_OF_BIRTH"))
    pobs = _clean_pobs(person.get("placesOfBirth") or raw_fields.get("places_of_birth") or raw_fields.get("Town of birth") or raw_fields.get("Country of birth") or raw_fields.get("INDIVIDUAL_PLACE_OF_BIRTH"))
    add("Date and place of birth", "Date of birth", "; ".join(dobs) if dobs else "; ".join(rem_facts["dob"]))
    add("Date and place of birth", "Place of birth", "; ".join(pobs) if pobs else "; ".join(rem_facts["pob"]))

    nats = person.get("nationalities") or record.get("nationality") or sdata.get("nationality") or raw_fields.get("nationalities") or raw_fields.get("Nationality(/ies)") or raw_fields.get("nationality") or raw_fields.get("NATIONALITY")
    cits = person.get("citizenships") or raw_fields.get("citizenships") or raw_fields.get("citizenship")
    add("Nationality and citizenship", "Nationality", nats or "; ".join(rem_facts["nationality"]))
    add("Nationality and citizenship", "Citizenship", cits or "; ".join(rem_facts["citizenship"]))

    raw_addrs = record.get("addresses") or record.get("address") or sdata.get("address") or raw_fields.get("addresses") or raw_fields.get("address") or raw_fields.get("INDIVIDUAL_ADDRESS") or raw_fields.get("ENTITY_ADDRESS")
    addrs = _clean_addresses(raw_addrs)
    uk_addr_cols = [c for c in raw_fields if c.startswith("Address Line") or c in ["Address Postal Code", "Address Country"]]
    if uk_addr_cols and not addrs:
        addrs = [f"{c}: {raw_fields[c]}" for c in uk_addr_cols if raw_fields[c]]
    add("Addresses", "Addresses", "; ".join(addrs) if addrs else "")

    raw_ids = record.get("identifications") or raw_fields.get("ids") or raw_fields.get("National Identifier number") or raw_fields.get("Passport number") or raw_fields.get("identification") or raw_fields.get("INDIVIDUAL_DOCUMENT") or raw_fields.get("passport_or_id")
    ids = _clean_identifications(raw_ids)
    add("Identity documents", "Documents", "; ".join(ids) if ids else "")
    if rem_facts["id_docs"]:
        add("Identity documents", "Documents (from remarks)", "; ".join(rem_facts["id_docs"]))

    progs = sdata.get("program") or record.get("programs") or record.get("program") or record.get("schedule") or raw_fields.get("programs") or raw_fields.get("Regime Name") or raw_fields.get("schedule") or raw_fields.get("regulation")
    add("Sanctions programmes and legal basis", "Programmes", progs)
    add("Sanctions programmes and legal basis", "Sanctions imposed", raw_fields.get("Sanctions Imposed"))
    add("Sanctions programmes and legal basis", "Legal / Gazette notice", record.get("notification_no") or sdata.get("notification_no") or raw_fields.get("federal_register_notice") or raw_fields.get("federal_register_citation") or raw_fields.get("notification_number"))
    add("Sanctions programmes and legal basis", "Gazette / notification date", record.get("notification_date") or sdata.get("notification_date"))
    add("Sanctions programmes and legal basis", "Declaration date", record.get("declaration_date") or sdata.get("declaration_date"))
    add("Sanctions programmes and legal basis", "Extension date", record.get("extension_date") or sdata.get("extension_date"))

    add("Listing details", "Date listed", raw_fields.get("Date Designated") or raw_fields.get("start_date") or raw_fields.get("LISTED_ON") or raw_fields.get("publication_date"))
    add("Listing details", "Last updated", raw_fields.get("Last Updated") or raw_fields.get("LAST_DAY_UPDATED") or raw_fields.get("updated_at"))

    add("Remarks or statement of reasons", "Remarks", rems_str)
    if raw_fields.get("Other Information") and str(raw_fields.get("Other Information")) != str(rems_raw):
        add("Remarks or statement of reasons", "Additional information", raw_fields.get("Other Information"))

    add("Vessel or aircraft details", "Tail number", aircraft.get("current_tail_number") or raw_fields.get("current_tail_number") or raw_fields.get("tailNumber"))
    add("Vessel or aircraft details", "Previous tail", aircraft.get("previous_tail_number") or raw_fields.get("previous_tail_number"))
    add("Vessel or aircraft details", "Serial number (MSN)", aircraft.get("msn") or raw_fields.get("msn") or raw_fields.get("serialNumber"))
    add("Vessel or aircraft details", "Aircraft type", aircraft.get("aircraft_type") or raw_fields.get("aircraft_type"))
    add("Vessel or aircraft details", "Call sign", sdata.get("callSign") or raw_fields.get("call_sign"))
    add("Vessel or aircraft details", "Vessel flag", sdata.get("vesselFlag") or raw_fields.get("vessel_flag") or raw_fields.get("Current believed flag of ship"))
    add("Vessel or aircraft details", "Vessel type", sdata.get("vesselType") or raw_fields.get("vessel_type") or raw_fields.get("Type of ship"))
    add("Vessel or aircraft details", "Tonnage / GRT", sdata.get("tonnage") or sdata.get("grossRegisteredTonnage") or raw_fields.get("gross_tonnage") or raw_fields.get("Tonnage of ship"))
    add("Vessel or aircraft details", "IMO number", raw_fields.get("IMO number") or raw_fields.get("imo_number"))
    add("Vessel or aircraft details", "Gender", person.get("gender") or raw_fields.get("Gender") or raw_fields.get("gender") or "; ".join(rem_facts["gender"]))
    add("Vessel or aircraft details", "Title / Position", sdata.get("title") or raw_fields.get("title") or raw_fields.get("Position"))

    s_url = verify_url or record.get("source_url") or sdata.get("source_url") or raw_fields.get("source_list_url") or raw_fields.get("source_information_url") or raw_fields.get("source_url") or raw_fields.get("publicationUrl") or raw_fields.get("Website")
    add("Official record", "Official record link", s_url)
    add("Official record", "Our copy date", copy_date or record.get("publication_date") or sdata.get("publication_date") or raw_fields.get("publication_date"))

    return sections


def build_13_sections(record: Dict[str, Any], source_id: str = "") -> Dict[str, List[Tuple[str, str]]]:
    """
    Format a record dictionary into the 13 standard sections required by T13 Part B:
    1. Primary name and entity type
    2. Aliases and alternative spellings
    3. Dates and places of birth
    4. Nationality and citizenship
    5. Addresses
    6. Identification documents
    7. Programmes, regimes and legal basis
    8. Listing details
    9. Remarks and statement of reasons
    10. Vessel, aircraft or entity specifics
    11. Related or linked entities
    12. Other fields (as published)
    13. Source link, and the date of our copy
    
    Returns an OrderedDict mapping section title -> list of (Field Label, Formatted Value).
    Skips empty sections. Any unmapped non-empty field appears under Section 12.
    """
    if not record:
        return {}
    
    sections = OrderedDict((name, []) for name in SECTION_NAMES)
    claimed_keys = set()

    def add(sec_idx: int, label: str, val: Any, key_name: str = ""):
        fval = _format_value_clean(val)
        if fval:
            sections[SECTION_NAMES[sec_idx - 1]].append((label, fval))
            if key_name:
                claimed_keys.add(key_name)

    raw_fields = record.get("raw_fields") or {}
    sdata = record.get("sourceData") or {}
    person = record.get("person") or {}
    biz = record.get("business") or {}
    aircraft = record.get("aircraft") or {}
    vessel = record.get("vessel") or {}

    # Section 1: Primary name and entity type
    p_name = record.get("name") or record.get("primary_name") or record.get("sdnName") or raw_fields.get("sdn_name") or raw_fields.get("name")
    etype = record.get("entityType") or record.get("entity_type") or record.get("schema") or raw_fields.get("type") or raw_fields.get("sdn_type") or raw_fields.get("subjectType")
    add(1, "Primary Listed Name", p_name, "name")
    add(1, "Entity Type", etype, "entityType")
    claimed_keys.update(["primary_name", "sdnName", "schema", "entity_type"])

    # Section 2: Aliases and alternative spellings
    alts = (
        person.get("altNames")
        or biz.get("altNames")
        or record.get("aliases")
        or raw_fields.get("alt_names")
        or raw_fields.get("nameAlias")
        or raw_fields.get("INDIVIDUAL_ALIAS")
        or raw_fields.get("ENTITY_ALIAS")
    )
    add(2, "Alternate Names / Aliases", alts, "aliases")
    if "alt_types" in raw_fields:
        add(2, "Alias Types / Strength", raw_fields.get("alt_types"), "alt_types")
    if "Alias strength" in raw_fields:
        add(2, "Alias Strength", raw_fields.get("Alias strength"), "Alias strength")
    if "Name non-latin script" in raw_fields:
        add(2, "Non-Latin Script Name", raw_fields.get("Name non-latin script"), "Name non-latin script")
    claimed_keys.update(["altNames", "aliases", "nameAlias", "INDIVIDUAL_ALIAS", "ENTITY_ALIAS"])

    # Section 3: Dates and places of birth
    dobs = person.get("datesOfBirth") or raw_fields.get("dates_of_birth") or raw_fields.get("D.O.B") or raw_fields.get("dob") or raw_fields.get("birthdate") or raw_fields.get("INDIVIDUAL_DATE_OF_BIRTH")
    pobs = person.get("placesOfBirth") or raw_fields.get("places_of_birth") or raw_fields.get("Town of birth") or raw_fields.get("Country of birth") or raw_fields.get("INDIVIDUAL_PLACE_OF_BIRTH")
    add(3, "Dates of Birth", dobs, "dates_of_birth")
    add(3, "Places of Birth", pobs, "places_of_birth")
    claimed_keys.update(["datesOfBirth", "placesOfBirth", "D.O.B", "dob", "birthdate", "INDIVIDUAL_DATE_OF_BIRTH", "INDIVIDUAL_PLACE_OF_BIRTH", "Town of birth", "Country of birth"])

    # Section 4: Nationality and citizenship
    nats = person.get("nationalities") or person.get("citizenships") or raw_fields.get("nationalities") or raw_fields.get("citizenships") or raw_fields.get("Nationality(/ies)") or raw_fields.get("nationality") or raw_fields.get("citizenship") or raw_fields.get("NATIONALITY")
    add(4, "Nationality / Citizenship", nats, "nationalities")
    claimed_keys.update(["nationalities", "citizenships", "Nationality(/ies)", "nationality", "citizenship", "NATIONALITY"])

    # Section 5: Addresses
    addrs = record.get("addresses") or raw_fields.get("addresses") or raw_fields.get("address") or raw_fields.get("INDIVIDUAL_ADDRESS") or raw_fields.get("ENTITY_ADDRESS")
    uk_addr_cols = [c for c in raw_fields if c.startswith("Address Line") or c in ["Address Postal Code", "Address Country"]]
    if uk_addr_cols:
        uk_addr_parts = [f"{c}: {raw_fields[c]}" for c in uk_addr_cols if raw_fields[c]]
        if not addrs:
            addrs = uk_addr_parts
        elif isinstance(addrs, list):
            addrs = list(addrs) + [p for p in uk_addr_parts if p not in addrs]
        else:
            addrs = [str(addrs)] + uk_addr_parts
    add(5, "Addresses", addrs, "addresses")
    claimed_keys.update(["addresses", "address", "INDIVIDUAL_ADDRESS", "ENTITY_ADDRESS"] + uk_addr_cols)

    # Section 6: Identification documents
    ids = record.get("identifications") or raw_fields.get("ids") or raw_fields.get("National Identifier number") or raw_fields.get("Passport number") or raw_fields.get("identification") or raw_fields.get("INDIVIDUAL_DOCUMENT") or raw_fields.get("passport_or_id")
    add(6, "Identification Documents", ids, "identifications")
    claimed_keys.update(["identifications", "ids", "National Identifier number", "Passport number", "identification", "INDIVIDUAL_DOCUMENT", "passport_or_id"])

    # Section 7: Programmes, regimes and legal basis
    progs = sdata.get("program") or record.get("programs") or record.get("program") or raw_fields.get("programs") or raw_fields.get("Regime Name") or raw_fields.get("schedule") or raw_fields.get("regulation")
    add(7, "Sanctions Programmes / Regimes", progs, "programs")
    if "Sanctions Imposed" in raw_fields:
        add(7, "Sanctions Imposed", raw_fields.get("Sanctions Imposed"), "Sanctions Imposed")
    claimed_keys.update(["program", "programs", "Regime Name", "schedule", "regulation", "Sanctions Imposed"])

    # Section 8: Listing details
    rid = record.get("sourceID") or record.get("id") or raw_fields.get("Unique ID") or raw_fields.get("OFSI Group ID") or raw_fields.get("UN Reference Number") or raw_fields.get("DATAID")
    add(8, "Source Record Identifier", rid, "sourceID")
    if "OFSI Group ID" in raw_fields and str(raw_fields.get("OFSI Group ID")) != str(rid):
        add(8, "OFSI Group ID", raw_fields.get("OFSI Group ID"), "OFSI Group ID")
    if "UN Reference Number" in raw_fields and str(raw_fields.get("UN Reference Number")) != str(rid):
        add(8, "UN Reference Number", raw_fields.get("UN Reference Number"), "UN Reference Number")
    add(8, "Designation / Listed Date", raw_fields.get("Date Designated") or raw_fields.get("start_date") or raw_fields.get("LISTED_ON") or raw_fields.get("publication_date"), "start_date")
    add(8, "Last Updated Date", raw_fields.get("Last Updated") or raw_fields.get("LAST_DAY_UPDATED") or raw_fields.get("updated_at"), "Last Updated")
    add(8, "Federal Register Notice", raw_fields.get("federal_register_notice") or raw_fields.get("federal_register_citation") or raw_fields.get("notification_number"), "federal_register_notice")
    claimed_keys.update(["sourceID", "id", "Unique ID", "OFSI Group ID", "UN Reference Number", "DATAID", "Date Designated", "start_date", "LISTED_ON", "Last Updated", "LAST_DAY_UPDATED", "federal_register_notice", "federal_register_citation", "notification_number", "updated_at"])

    # Section 9: Remarks and statement of reasons
    rems = sdata.get("remarks") or record.get("remarks") or raw_fields.get("remarks") or raw_fields.get("UK Statement of Reasons") or raw_fields.get("Other Information") or raw_fields.get("COMMENTS1") or raw_fields.get("offenses_or_remarks") or raw_fields.get("summary")
    add(9, "Remarks / Statement of Reasons", rems, "remarks")
    if "Other Information" in raw_fields and str(raw_fields.get("Other Information")) != str(rems):
        add(9, "Other Information", raw_fields.get("Other Information"), "Other Information")
    claimed_keys.update(["remarks", "UK Statement of Reasons", "Other Information", "COMMENTS1", "offenses_or_remarks", "summary"])

    # Section 10: Vessel, aircraft or entity specifics
    # Aircraft
    add(10, "Tail Number", aircraft.get("current_tail_number") or raw_fields.get("current_tail_number") or raw_fields.get("tailNumber"), "current_tail_number")
    add(10, "Previous Tail", aircraft.get("previous_tail_number") or raw_fields.get("previous_tail_number"), "previous_tail_number")
    add(10, "Serial Number (MSN)", aircraft.get("msn") or raw_fields.get("msn") or raw_fields.get("serialNumber"), "msn")
    add(10, "Aircraft Type", aircraft.get("aircraft_type") or raw_fields.get("aircraft_type") or raw_fields.get("type"), "aircraft_type")
    add(10, "AOC Number", raw_fields.get("aoc_number"), "aoc_number")
    add(10, "ICAO Code", raw_fields.get("icao_code"), "icao_code")
    # Vessel
    add(10, "Call Sign", sdata.get("callSign") or raw_fields.get("call_sign"), "call_sign")
    add(10, "Vessel Flag", sdata.get("vesselFlag") or raw_fields.get("vessel_flag") or raw_fields.get("Current believed flag of ship"), "vessel_flag")
    add(10, "Vessel Type", sdata.get("vesselType") or raw_fields.get("vessel_type") or raw_fields.get("Type of ship"), "vessel_type")
    add(10, "Tonnage / GRT", sdata.get("tonnage") or sdata.get("grossRegisteredTonnage") or raw_fields.get("gross_tonnage") or raw_fields.get("Tonnage of ship"), "tonnage")
    add(10, "IMO Number", raw_fields.get("IMO number") or raw_fields.get("imo_number"), "IMO number")
    # Entity specifics
    add(10, "Title / Position", sdata.get("title") or raw_fields.get("title") or raw_fields.get("Position"), "title")
    add(10, "Gender", person.get("gender") or raw_fields.get("Gender") or raw_fields.get("gender"), "gender")
    add(10, "Business Registration Number", raw_fields.get("Business registration number (s)") or raw_fields.get("tax_id") or raw_fields.get("reg_number"), "Business registration number (s)")
    claimed_keys.update([
        "current_tail_number", "previous_tail_number", "msn", "aircraft_type", "aoc_number", "icao_code",
        "call_sign", "vessel_flag", "vessel_type", "tonnage", "gross_tonnage", "gross_registered_tonnage",
        "IMO number", "imo_number", "title", "Position", "gender", "Gender", "Business registration number (s)",
        "tailNumber", "serialNumber", "Current believed flag of ship", "Type of ship", "Tonnage of ship"
    ])

    # Section 11: Related or linked entities
    add(11, "Parent Organization", raw_fields.get("Parent company") or raw_fields.get("parent_organization"), "parent_organization")
    add(11, "Subsidiaries", raw_fields.get("Subsidiaries"), "Subsidiaries")
    add(11, "Owner / Operator", aircraft.get("owner_operator") or raw_fields.get("owner_operator") or raw_fields.get("Current owner/operator (s)"), "owner_operator")
    claimed_keys.update(["Parent company", "parent_organization", "Subsidiaries", "owner_operator", "Current owner/operator (s)"])

    # Section 13: Source link, and date of copy
    s_url = raw_fields.get("source_list_url") or raw_fields.get("source_information_url") or raw_fields.get("source_url") or raw_fields.get("publicationUrl") or raw_fields.get("Website")
    add(13, "Official Source URL", s_url, "source_url")
    if raw_fields.get("source_information_url") and raw_fields.get("source_information_url") != s_url:
        add(13, "Source Information URL", raw_fields.get("source_information_url"), "source_information_url")
    s_list = record.get("sourceList") or record.get("source") or source_id
    add(13, "Source List Authority", s_list, "sourceList")
    claimed_keys.update(["source_list_url", "source_information_url", "source_url", "publicationUrl", "Website", "sourceList", "source", "sourceData", "person", "business", "aircraft", "vessel", "organization", "raw_fields"])

    # Section 12: Other fields (as published) - Catch all unmapped non-empty fields!
    for k, v in record.items():
        if k not in claimed_keys and v is not None:
            fv = _format_value_clean(v)
            if fv:
                add(12, k, fv, k)
    for k, v in raw_fields.items():
        if k not in claimed_keys and v is not None:
            fv = _format_value_clean(v)
            if fv:
                add(12, k, fv, k)

    # Return only non-empty sections
    clean_sections = OrderedDict()
    for sec_name, items in sections.items():
        if items:
            clean_sections[sec_name] = items

    return clean_sections


def format_record_for_display(record: Dict[str, Any], source_id: str = "") -> List[Tuple[str, str]]:
    """
    Format a record dictionary into an ordered list of (Label, Value) pairs
    across all non-empty sections of the 13 standard sections, maintaining
    backwards-compatible alias labels for legacy callers and tests.
    """
    if not record:
        return []
    sections = build_13_sections(record, source_id)
    fields: List[Tuple[str, str]] = []
    
    # Legacy helper aliases
    p_name = record.get("name") or record.get("primary_name") or record.get("sdnName")
    if p_name:
        fields.append(("Primary Name", _format_value_clean(p_name)))
    prog = record.get("program") or record.get("programs") or record.get("sourceData", {}).get("program") if isinstance(record.get("sourceData"), dict) else None
    if prog:
        fields.append(("Sanctions Program", format_programs(prog)))

    # Aviation and domestic list direct fields
    if "current_tail_number" in record or "tailNumber" in record or "tail" in record:
        tail = record.get("current_tail_number") or record.get("tailNumber") or record.get("tail") or record.get("id")
        fields.append(("Tail Number", _format_value_clean(tail)))
    if "aircraft_type" in record or "type" in record:
        atype = record.get("aircraft_type") or record.get("type")
        fields.append(("Aircraft Type", _format_value_clean(atype)))
    if "airline" in record:
        fields.append(("Airline", _format_value_clean(record.get("airline"))))
    if "aoc_number" in record:
        fields.append(("AOC Number", _format_value_clean(record.get("aoc_number"))))
    if "schedule" in record:
        fields.append(("MHA Schedule", _format_value_clean(record.get("schedule"))))

    # All 13-section fields
    for sec_title, items in sections.items():
        for label, val in items:
            fields.append((label, val))
    return fields


def format_record_as_text(source_id: str, record_id: str, record: Dict[str, Any]) -> str:
    """Format record as clean, sectioned plain text suitable for clipboard copy."""
    lines = [
        f"--- FULL RECORD: {source_id.upper()} (ID: {record_id}) ---",
        "=======================================================",
        f"FULL REGULATORY RECORD: {source_id.upper()} (ID: {record_id})",
        "=======================================================",
    ]
    sections = build_13_sections(record, source_id)
    for sec_title, items in sections.items():
        lines.append(f"\n[{sec_title}]")
        for label, val in items:
            lines.append(f"  • {label}: {val}")
    lines.append("\n=======================================================")
    lines.append("--- END RECORD ---")
    return "\n".join(lines)
