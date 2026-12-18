"""
Sanctions List Loader
Contains portions derived from Moov Watchman (Apache-2.0); modified.
Reads official download files and constructs in-memory searchable entities:
- us_ofac: OFAC ent_num (e.g. '18715')
- us_csl: CSL id (e.g. '1d6ca9a675')
- uk_csl: UniqueID (e.g. 'RUS0250')
- eu_csl: EntityLogicalID (e.g. '18720')
- un_csl: UN-{DATAID} (e.g. 'UN-6907993')
"""

from collections import defaultdict
import csv
csv.field_size_limit(max(csv.field_size_limit(), 50 * 1024 * 1024))
import hashlib
import logging
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Set, Tuple
import defusedxml.ElementTree as ET
from defusedxml.common import DefusedXmlException

from modules.common.alias_splitter import split_alias_parts
from modules.engine.name_prep import (
    prepare_name,
    reorder_sdn_name,
    remove_stopwords,
)

from modules.common.patterns import TAIL_NUMBER_RE

logger = logging.getLogger(__name__)


class SourceLoadError(RuntimeError):
    """Typed error raised when a sanctions source file cannot be parsed or fails schema validation."""

AKA_REGEX = re.compile(r"(?i)a\.k\.a\.\s+'([^']+)'")
IMO_REGEX = re.compile(r"(?i)\bIMO\s*[:#-]?\s*(\d{7})\b")
MSN_REGEX = re.compile(r"(?i)\b(?:MSN|serial\s*(?:no|number)?)\s*[:#-]?\s*(\d+)\b")
REMARKS_ID_REGEX = re.compile(
    r"(?i)\b(?:Passport|National\s+ID(?:\s+No\.?)?|Registration(?:\s+(?:ID|Number|No\.?))?|Tax\s+ID(?:\s+No\.?)?|Cedula(?:\s+No\.?)?|DNI|CIN|INN|OGRN|SSN|Identification(?:\s+(?:Number|No\.?))?)\s*[:#-]?\s*([A-Z0-9][A-Z0-9 /\-]{3,24}?)(?=\s*\(|\s+issued|\s+alt|\s*[;\n\r\.]|$)"
)


def extract_identifiers(text: str, source_id: str) -> Set[str]:
    """Extract searchable identifiers: source ID, IMO, tail registration, MSN, passport, and national/reg IDs."""
    ids = set()
    sid = source_id.strip().lower()
    if sid:
        ids.add(sid)
        ids.add(sid.replace("-", "").replace("_", ""))

    if text:
        for imo in IMO_REGEX.findall(text):
            ids.add(f"imo {imo}".lower())
            ids.add(f"imo{imo}".lower())
            ids.add(imo.lower())
        for prefix, suffix in TAIL_NUMBER_RE.findall(text):
            if any(ch.isdigit() for ch in suffix) or len(prefix) <= 2:
                tail = f"{prefix}-{suffix}"
                ids.add(tail.lower())
                ids.add(tail.lower().replace("-", ""))
        for msn in MSN_REGEX.findall(text):
            ids.add(f"msn {msn}".lower())
            ids.add(f"msn{msn}".lower())
            ids.add(msn.lower())
        for seg in re.split(r"[;\n\r]+", text):
            for raw_id in REMARKS_ID_REGEX.findall(seg):
                val = raw_id.strip().lower()
                if val and any(ch.isdigit() for ch in val):
                    ids.add(val)
                    alnum = re.sub(r"[^\w]", "", val)
                    if len(alnum) >= 4:
                        ids.add(alnum)
    return ids


SOUNDEX_MAP_LOWER = {
    "a": "A", "e": "A", "i": "A", "o": "A", "u": "A", "y": "A",
    "b": "B", "f": "B", "p": "B", "v": "B",
    "c": "C", "g": "C", "j": "C", "k": "C", "q": "C", "s": "C", "x": "C", "z": "C",
    "d": "D", "t": "D",
    "l": "L",
    "m": "M", "n": "M",
    "r": "R",
    "h": "H", "w": "H",
}


class EntityRecord:
    __slots__ = (
        "source",
        "source_id",
        "name",
        "entity_type",
        "prepared_name",
        "primary_tokens",
        "alt_tokens_list",
        "historical_tokens_list",
        "raw_entity",
        "identifiers",
        "soundex_classes",
        "orig_script_names",
    )

    def __init__(
        self,
        source: str,
        source_id: str,
        name: str,
        entity_type: str,
        prepared_name: str,
        primary_tokens: List[str],
        alt_tokens_list: List[List[str]],
        historical_tokens_list: List[List[str]],
        raw_entity: Dict[str, Any],
        identifiers: Optional[Set[str]] = None,
    ):
        self.source = source
        self.source_id = source_id
        self.name = name
        self.entity_type = entity_type
        self.prepared_name = prepared_name
        self.primary_tokens = primary_tokens
        self.alt_tokens_list = alt_tokens_list
        self.historical_tokens_list = historical_tokens_list
        self.raw_entity = raw_entity
        self.identifiers = identifiers or {source_id.lower()}

        # Collect any non-Latin / original-script names for direct Unicode matching
        orig_names: List[str] = []
        rf = raw_entity.get("raw_fields") or {}
        for k in ("NAME_ORIGINAL_SCRIPT", "Name non-latin script"):
            v = rf.get(k)
            if isinstance(v, str) and v.strip() and any(ord(c) > 127 for c in v):
                orig_names.append(v.strip())
        for bucket_k in ("person", "business", "aircraft", "vessel"):
            sub = raw_entity.get(bucket_k) or {}
            for cand in [sub.get("name")] + list(sub.get("altNames") or []):
                if isinstance(cand, str) and cand.strip() and any(ord(c) > 127 for c in cand):
                    if cand.strip() not in orig_names:
                        orig_names.append(cand.strip())
        if isinstance(name, str) and name.strip() and any(ord(c) > 127 for c in name):
            if name.strip() not in orig_names:
                orig_names.insert(0, name.strip())
        self.orig_script_names = orig_names

        # Precompute Soundex first-character classes for fast disjoint filtering
        s_classes = {SOUNDEX_MAP_LOWER.get(t[0], t[0]) for t in primary_tokens if t}
        for alt in alt_tokens_list:
            s_classes.update(SOUNDEX_MAP_LOWER.get(t[0], t[0]) for t in alt if t)
        for h in historical_tokens_list:
            s_classes.update(SOUNDEX_MAP_LOWER.get(t[0], t[0]) for t in h if t)
        self.soundex_classes = s_classes

    def to_ftm(self) -> List[Any]:
        """Emit FollowTheMoney EntityProxy objects for this EntityRecord."""
        from modules.ftm.bridge import entity_record_to_ftm_proxies
        return entity_record_to_ftm_proxies(self)


def load_ofac_sdn(path: Path) -> Tuple[List[EntityRecord], str]:
    if not path.is_file():
        return [], ""
    raw_bytes = path.read_bytes()
    list_hash = hashlib.sha256(raw_bytes).hexdigest()

    # Also load alt.csv if present in the same directory
    alt_file = path.parent / "us_ofac_alt.csv"
    if not alt_file.is_file():
        alt_file = path.parent / "alt.csv"

    alt_map: Dict[str, List[str]] = defaultdict(list)
    if alt_file.is_file():
        try:
            with open(alt_file, "r", encoding="utf-8", errors="ignore") as af:
                for arow in csv.reader(af):
                    if len(arow) >= 4 and arow[0].strip().isdigit():
                        ent_id = arow[0].strip()
                        alt_name = arow[3].strip()
                        if alt_name and alt_name != "-0- ":
                            alt_map[ent_id].append(alt_name)
        except Exception as e:
            logger.warning(f"Notice reading alt.csv: {e}")

    records: List[EntityRecord] = []

    try:
        f = open(path, "r", encoding="utf-8", errors="ignore")
    except SourceLoadError:
        raise
    except Exception as e:
        raise SourceLoadError(f'Source parse failed: {e}') from e

    try:
        r = csv.reader(f)
        r = csv.reader(f)
        for row in r:
            if not row or len(row) < 4:
                continue
            ent_num = row[0].strip()
            if not ent_num.isdigit():
                continue
            raw_name = row[1].strip()
            sdn_type = row[2].strip() if len(row) > 2 else ""
            program = [x.strip() for x in (row[3].split(",") if len(row) > 3 else []) if x.strip()]
            remarks = row[11].strip() if len(row) > 11 else ""

            type_lower = sdn_type.lower()
            if type_lower == "individual":
                mapped_type = "person"
                disp_name = reorder_sdn_name(raw_name, sdn_type)
            elif type_lower == "vessel":
                mapped_type = "vessel"
                disp_name = raw_name
            elif type_lower == "aircraft":
                mapped_type = "aircraft"
                disp_name = raw_name
            else:
                mapped_type = "business"
                disp_name = raw_name

            ofac_dobs = [
                m.strip()
                for m in re.findall(r"(?i)(?:^|[;\s])(?:alt\.\s*)?DOB\s+([^;\n]+)", remarks or "")
                if m.strip()
            ]

            # Load-time alias splitting on listed name
            disp_parts = split_alias_parts(disp_name)
            primary_disp = disp_parts[0] if disp_parts else disp_name
            extra_disp_alts = disp_parts[1:] if len(disp_parts) > 1 else []

            norm_name, former = prepare_name(primary_disp, mapped_type)

            # Combined alternate names from alt.csv, remarks (a.k.a.), and load-time splitting
            alts_seen = set()
            alts_combined = []

            for extra in extra_disp_alts:
                if extra and extra.lower() != primary_disp.lower() and extra not in alts_seen:
                    alts_seen.add(extra)
                    alts_combined.append(extra)

            for a in alt_map.get(ent_num, []):
                for part in split_alias_parts(a):
                    if part and part.lower() != primary_disp.lower() and part not in alts_seen:
                        alts_seen.add(part)
                        alts_combined.append(part)

            for a in AKA_REGEX.findall(remarks):
                for part in split_alias_parts(a):
                    if part and part.lower() != primary_disp.lower() and part not in alts_seen:
                        alts_seen.add(part)
                        alts_combined.append(part)

            alt_tokens: List[List[str]] = []
            for a in alts_combined:
                cleaned_alt = reorder_sdn_name(a, sdn_type) if mapped_type == "person" else a
                alt_norm, alt_former = prepare_name(cleaned_alt, mapped_type)
                if alt_norm:
                    toks = remove_stopwords(alt_norm)
                    if toks:
                        alt_tokens.append(toks)
                for af in alt_former:
                    if af:
                        former.append(af)

            title_c = row[4].strip() if len(row) > 4 else ""
            call_c = row[5].strip() if len(row) > 5 else ""
            vtype_c = row[6].strip() if len(row) > 6 else ""
            ton_c = row[7].strip() if len(row) > 7 else ""
            grt_c = row[8].strip() if len(row) > 8 else ""
            flag_c = row[9].strip() if len(row) > 9 else ""
            owner_c = row[10].strip() if len(row) > 10 else ""
            raw_fields = {
                "ent_num": ent_num,
                "sdn_name": raw_name,
                "sdn_type": sdn_type,
                "program": ",".join(program),
                "title": title_c,
                "call_sign": call_c,
                "vessel_type": vtype_c,
                "tonnage": ton_c,
                "grt": grt_c,
                "vessel_flag": flag_c,
                "vessel_owner": owner_c,
                "remarks": remarks,
                "alt_names": alts_combined,
            }
            raw_dict = {
                "name": raw_name,
                "entityType": mapped_type,
                "sourceList": "us_ofac",
                "source": "us_ofac",
                "sourceID": ent_num,
                "person": (
                    {"name": primary_disp, "altNames": alts_combined, **({"birthDate": ofac_dobs[0]} if ofac_dobs else {})}
                    if mapped_type == "person" else None
                ),
                "business": {"name": primary_disp, "altNames": alts_combined} if mapped_type == "business" else None,
                "aircraft": {"name": primary_disp, "altNames": alts_combined} if mapped_type == "aircraft" else None,
                "vessel": {"name": primary_disp, "altNames": alts_combined} if mapped_type == "vessel" else None,
                "organization": None,
                "addresses": [],
                "sourceData": {
                    "entityID": ent_num,
                    "sdnName": raw_name,
                    "program": program,
                    "title": title_c,
                    "callSign": call_c,
                    "vesselType": vtype_c,
                    "tonnage": ton_c,
                    "grossRegisteredTonnage": grt_c,
                    "vesselFlag": flag_c,
                    "vesselOwner": owner_c,
                    "remarks": remarks,
                    **({"birthDates": ofac_dobs} if ofac_dobs else {}),
                },
                "raw_fields": {k: v for k, v in raw_fields.items() if v and v != "-0- "},
            }

            all_ids = extract_identifiers(f"{raw_name} {remarks}", ent_num)

            records.append(
                EntityRecord(
                    source="us_ofac",
                    source_id=ent_num,
                    name=raw_name,
                    entity_type=mapped_type,
                    prepared_name=norm_name,
                    primary_tokens=remove_stopwords(norm_name),
                    alt_tokens_list=alt_tokens,
                    historical_tokens_list=[remove_stopwords(f) for f in former if f],
                    raw_entity=raw_dict,
                    identifiers=all_ids,
                )
            )
    except SourceLoadError:
        raise
    except Exception as e:
        raise SourceLoadError(f'Source parse failed: {e}') from e
    finally:
        f.close()
    if not records:
        raise SourceLoadError("us_ofac_sdn.csv: parsed 0 valid records (empty or invalid schema)")
    return records, list_hash


def load_us_csl(path: Path) -> Tuple[List[EntityRecord], str]:
    if not path.is_file():
        return [], ""
    raw_bytes = path.read_bytes()
    list_hash = hashlib.sha256(raw_bytes).hexdigest()
    records: List[EntityRecord] = []

    try:
        f = open(path, "r", encoding="utf-8", errors="ignore")
    except SourceLoadError:
        raise
    except Exception as e:
        raise SourceLoadError(f'Source parse failed: {e}') from e

    try:
        r = csv.reader(f)
        try:
            header = next(r)
            if not header or len(header) < 5 or not any("name" in col.lower() for col in header):
                raise SourceLoadError("Missing or invalid CSV header")
        except StopIteration:
            return [], list_hash
        for row in r:
            if not row:
                continue
            source_field = row[1].lower() if len(row) > 1 else ""
            if "specially designated nationals" in source_field:
                continue
            rec_id = row[0].strip()
            name = row[5].strip() if len(row) > 5 else ""
            csl_type = row[3].strip().lower() if len(row) > 3 and row[3].strip() else "business"
            if csl_type == "individual":
                mapped_type = "person"
            elif csl_type == "vessel":
                mapped_type = "vessel"
            elif csl_type == "aircraft":
                mapped_type = "aircraft"
            else:
                mapped_type = "business"
            alt_names = [a.strip() for a in (row[22].split(";") if len(row) > 22 else []) if a.strip()]
            programs = [row[4].strip()] if len(row) > 4 and row[4].strip() else []
            remarks = row[20].strip() if len(row) > 20 else ""

            # Load-time alias splitting on listed name and alternate names
            name_parts = split_alias_parts(name)
            primary_name = name_parts[0] if name_parts else name
            extra_alts = name_parts[1:] if len(name_parts) > 1 else []

            alts_seen = set()
            alts_combined = []

            for ea in extra_alts:
                if ea and ea.lower() != primary_name.lower() and ea not in alts_seen:
                    alts_seen.add(ea)
                    alts_combined.append(ea)

            for a in alt_names:
                for part in split_alias_parts(a):
                    if part and part.lower() != primary_name.lower() and part not in alts_seen:
                        alts_seen.add(part)
                        alts_combined.append(part)

            norm_name, former = prepare_name(primary_name, mapped_type)
            alt_tokens: List[List[str]] = []
            for a in alts_combined:
                anorm, aformer = prepare_name(a, mapped_type)
                if anorm:
                    toks = remove_stopwords(anorm)
                    if toks:
                        alt_tokens.append(toks)
                for af in aformer:
                    former.append(af)

            raw_fields = {
                header[i]: row[i].strip()
                for i in range(min(len(header), len(row)))
                if row[i].strip() and row[i].strip() not in ["-0-", "None", "null"]
            }
            csl_dob_raw = raw_fields.get("dates_of_birth") or ""
            csl_dobs = [p.strip() for p in re.split(r"[;\n]+", str(csl_dob_raw)) if p.strip()]
            raw_dict = {
                "name": name,
                "entityType": mapped_type,
                "sourceList": "us_csl",
                "source": "us_csl",
                "sourceID": rec_id,
                "person": (
                    {"name": primary_name, "altNames": alts_combined, **({"birthDate": csl_dobs[0]} if csl_dobs else {})}
                    if mapped_type == "person" else None
                ),
                "business": {"name": primary_name, "altNames": alts_combined} if mapped_type == "business" else None,
                "aircraft": {"name": primary_name, "altNames": alts_combined} if mapped_type == "aircraft" else None,
                "vessel": {"name": primary_name, "altNames": alts_combined} if mapped_type == "vessel" else None,
                "organization": None,
                "addresses": [raw_fields.get("addresses")] if raw_fields.get("addresses") else [],
                "sourceData": {
                    "id": rec_id,
                    "name": name,
                    "program": programs,
                    "title": raw_fields.get("title", ""),
                    "callSign": raw_fields.get("call_sign", ""),
                    "vesselType": raw_fields.get("vessel_type", ""),
                    "vesselFlag": raw_fields.get("vessel_flag", ""),
                    "vesselOwner": raw_fields.get("vessel_owner", ""),
                    "tonnage": raw_fields.get("gross_tonnage", ""),
                    **({"birthDates": csl_dobs} if csl_dobs else {}),
                    "grossRegisteredTonnage": raw_fields.get("gross_registered_tonnage", ""),
                    "remarks": remarks,
                },
                "raw_fields": raw_fields,
            }

            all_ids = extract_identifiers(f"{name} {remarks}", rec_id)

            records.append(
                EntityRecord(
                    source="us_csl",
                    source_id=rec_id,
                    name=name,
                    entity_type=mapped_type,
                    prepared_name=norm_name,
                    primary_tokens=remove_stopwords(norm_name),
                    alt_tokens_list=alt_tokens,
                    historical_tokens_list=[remove_stopwords(f) for f in former if f],
                    raw_entity=raw_dict,
                    identifiers=all_ids,
                )
            )
    except SourceLoadError:
        raise
    except Exception as e:
        raise SourceLoadError(f'Source parse failed: {e}') from e
    finally:
        f.close()
    if not records:
        raise SourceLoadError("us_csl.csv: parsed 0 valid records (empty or invalid schema)")
    return records, list_hash


def load_uk_csl(path: Path) -> Tuple[List[EntityRecord], str]:
    if not path.is_file():
        return [], ""
    raw_bytes = path.read_bytes()
    list_hash = hashlib.sha256(raw_bytes).hexdigest()
    groups: Dict[str, Dict[str, Any]] = {}

    try:
        f = open(path, "r", encoding="utf-8", errors="ignore")
    except SourceLoadError:
        raise
    except Exception as e:
        raise SourceLoadError(f'Source parse failed: {e}') from e

    try:
        r = csv.reader(f)
        try:
            h1 = next(r)
            h2 = next(r)
            header = h2 if len(h2) >= 5 else h1
            if not header or len(header) < 5 or not any("name" in col.lower() for col in header):
                raise SourceLoadError("Missing or invalid CSV header")
        except StopIteration:
            return [], list_hash
        col_idx = {col.strip().lower(): i for i, col in enumerate(header)}
        uid_col = col_idx.get("unique id")
        grp_col = col_idx.get("ofsi group id") if "ofsi group id" in col_idx else col_idx.get("group id")
        if uid_col is None and grp_col is None:
            raise SourceLoadError("uk_csl: Schema check failed - missing Unique ID / Group ID column")

        def _get(row: List[str], *names: str) -> str:
            for nm in names:
                idx = col_idx.get(nm.lower())
                if idx is not None and idx < len(row):
                    v = row[idx].strip()
                    if v:
                        return v
            return ""

        name_cols = [col_idx[nm] for nm in ("name 6", "name 1", "name 2", "name 3", "name 4", "name 5") if nm in col_idx]
        if not name_cols:
            name_cols = [i for col, i in col_idx.items() if "name" in col]
        if not name_cols:
            raise SourceLoadError("uk_csl: Schema check failed - no name columns found")

        for row in r:
            if not row or len(row) < 5:
                continue
            uid = (row[uid_col].strip() if uid_col is not None and uid_col < len(row) else "") or (
                row[grp_col].strip() if grp_col is not None and grp_col < len(row) else ""
            )
            if not uid:
                continue

            row_full_name = " ".join(
                row[i].strip() for i in name_cols if i < len(row) and row[i].strip()
            ).strip()

            desig_type = _get(row, "Designation Type", "Group Type", "Type", "Entity Type").lower()
            if desig_type == "individual":
                mapped_type = "person"
            elif desig_type in ("ship", "vessel"):
                mapped_type = "vessel"
            elif desig_type == "aircraft":
                mapped_type = "aircraft"
            elif desig_type == "entity":
                mapped_type = "business"
            else:
                gender = _get(row, "Gender").lower()
                dob = _get(row, "D.O.B", "D.O.B.", "DOB", "Date of Birth")
                passport = _get(row, "Passport Number", "Passport Details")
                ship_type = _get(row, "Type of ship", "Ship Type", "Vessel Type")
                if gender in ("male", "female") or dob or passport or "individual" in desig_type:
                    mapped_type = "person"
                elif ship_type or "ship" in desig_type or "vessel" in desig_type:
                    mapped_type = "vessel"
                elif "aircraft" in desig_type:
                    mapped_type = "aircraft"
                else:
                    mapped_type = "business"

            regime = _get(row, "Regime Name", "Regime")

            if uid not in groups:
                groups[uid] = {
                    "sourceID": uid,
                    "name": row_full_name,
                    "entityType": mapped_type,
                    "alt_names": set(),
                    "programs": set(),
                    "all_text": row_full_name,
                    "raw_fields": {},
                }
            if mapped_type == "person":
                groups[uid]["entityType"] = "person"

            if not groups[uid]["name"]:
                groups[uid]["name"] = row_full_name
            elif row_full_name and row_full_name != groups[uid]["name"]:
                groups[uid]["alt_names"].add(row_full_name)

            if regime:
                groups[uid]["programs"].add(regime)
            groups[uid]["all_text"] += " " + " ".join(row)
            for i, col in enumerate(header):
                if i < len(row) and row[i].strip() and row[i].strip() not in ["-0-", "None", "null"]:
                    if col not in groups[uid]["raw_fields"]:
                        groups[uid]["raw_fields"][col] = row[i].strip()
                    elif row[i].strip() not in groups[uid]["raw_fields"][col]:
                        groups[uid]["raw_fields"][col] += f"; {row[i].strip()}" 
    except SourceLoadError:
        raise
    except Exception as e:
        raise SourceLoadError(f'Source parse failed: {e}') from e
    finally:
        f.close()

    records: List[EntityRecord] = []
    for uid, d in groups.items():
        primary_name = d["name"]

        # Load-time splitting
        name_parts = split_alias_parts(primary_name)
        norm_primary = name_parts[0] if name_parts else primary_name
        extra_alts = name_parts[1:] if len(name_parts) > 1 else []

        alts_seen = set()
        alts_combined = []

        for ea in extra_alts:
            if ea and ea.lower() != norm_primary.lower() and ea not in alts_seen:
                alts_seen.add(ea)
                alts_combined.append(ea)

        for a in d["alt_names"]:
            for part in split_alias_parts(a):
                if part and part.lower() != norm_primary.lower() and part not in alts_seen:
                    alts_seen.add(part)
                    alts_combined.append(part)

        norm_name, former = prepare_name(norm_primary, d["entityType"])
        alt_tokens: List[List[str]] = []
        for a in alts_combined:
            anorm, aformer = prepare_name(a, d["entityType"])
            if anorm:
                toks = remove_stopwords(anorm)
                if toks:
                    alt_tokens.append(toks)
            for af in aformer:
                former.append(af)

        rf = d.get("raw_fields", {})
        uk_identifications: List[Dict[str, Any]] = []
        for id_col, id_type in (
            ("Passport Number", "passport"),
            ("National Identification Number", "national_id"),
            ("Business Registration Number", "registration"),
            ("IMO number", "imo"),
        ):
            val = (rf.get(id_col) or "").strip()
            if val:
                for part in re.split(r"[;,\n]+", val):
                    p = part.strip()
                    if p:
                        uk_identifications.append({"type": id_type, "idNumber": p})

        uk_dob_raw = rf.get("D.O.B") or rf.get("D.O.B.") or rf.get("DOB") or rf.get("Date of Birth") or ""
        uk_dobs = [p.strip() for p in re.split(r"[;\n]+", str(uk_dob_raw)) if p.strip()]
        raw_dict = {
            "name": primary_name,
            "entityType": d["entityType"],
            "sourceList": "uk_csl",
            "source": "uk_csl",
            "sourceID": uid,
            "person": (
                {"name": norm_primary, "altNames": alts_combined, **({"birthDate": uk_dobs[0]} if uk_dobs else {})}
                if d["entityType"] == "person" else None
            ),
            "business": {"name": norm_primary, "altNames": alts_combined} if d["entityType"] == "business" else None,
            "aircraft": {"name": norm_primary, "altNames": alts_combined} if d["entityType"] == "aircraft" else None,
            "vessel": {"name": norm_primary, "altNames": alts_combined} if d["entityType"] == "vessel" else None,
            "organization": None,
            "addresses": [rf.get("Address Country")] if rf.get("Address Country") else [],
            "identifications": uk_identifications,
            "sourceData": {
                "uniqueID": uid,
                "name": primary_name,
                "program": sorted(list(d["programs"])),
                "remarks": rf.get("UK Statement of Reasons") or rf.get("Other Information", ""),
                **({"birthDates": uk_dobs} if uk_dobs else {}),
            },
            "raw_fields": rf,
        }

        all_ids = extract_identifiers(d["all_text"], uid)
        for ident_obj in uk_identifications:
            num = str(ident_obj.get("idNumber") or "").strip().lower()
            if num:
                all_ids.add(num)
                all_ids.add(re.sub(r"[^\w]", "", num))

        records.append(
            EntityRecord(
                source="uk_csl",
                source_id=uid,
                name=primary_name,
                entity_type=d["entityType"],
                prepared_name=norm_name,
                primary_tokens=remove_stopwords(norm_name),
                alt_tokens_list=alt_tokens,
                historical_tokens_list=[remove_stopwords(f) for f in former if f],
                raw_entity=raw_dict,
                identifiers=all_ids,
            )
        )
    return records, list_hash


def load_eu_csl(path: Path) -> Tuple[List[EntityRecord], str]:
    if not path.is_file():
        return [], ""
    raw_bytes = path.read_bytes()
    list_hash = hashlib.sha256(raw_bytes).hexdigest()
    records: List[EntityRecord] = []

    try:
        for event, elem in ET.iterparse(str(path), events=("end",)):
            tag = elem.tag.split("}")[-1]
            if tag == "sanctionEntity":
                logical_id = elem.attrib.get("logicalId", "")
                st_el = elem.find(".//{*}subjectType")
                st_code = (st_el.attrib.get("code", "") if st_el is not None else elem.attrib.get("subjectType", "")).lower()
                st_cls = (st_el.attrib.get("classificationCode", "") if st_el is not None else "").lower()
                mapped_type = "person" if (st_code in ("person", "p") or st_cls == "p") else "business"
                alias_nodes = elem.findall(".//{*}nameAlias")
                # Order EU CSL aliases by their integer logicalId
                alias_nodes.sort(key=lambda x: int(x.attrib.get("logicalId", 0)) if x.attrib.get("logicalId", "").isdigit() else 99999999)
                names = []
                for name_alias in alias_nodes:
                    whole = name_alias.attrib.get("wholeName", "")
                    if whole:
                        names.append(whole)
                primary_name = names[0] if names else ""
                raw_alt_names = names[1:] if len(names) > 1 else []

                # Load-time splitting
                name_parts = split_alias_parts(primary_name)
                norm_primary = name_parts[0] if name_parts else primary_name
                extra_alts = name_parts[1:] if len(name_parts) > 1 else []

                alts_seen = set()
                alts_combined = []

                for ea in extra_alts:
                    if ea and ea.lower() != norm_primary.lower() and ea not in alts_seen:
                        alts_seen.add(ea)
                        alts_combined.append(ea)

                for a in raw_alt_names:
                    for part in split_alias_parts(a):
                        if part and part.lower() != norm_primary.lower() and part not in alts_seen:
                            alts_seen.add(part)
                            alts_combined.append(part)

                norm_name, former = prepare_name(norm_primary, mapped_type)
                alt_tokens: List[List[str]] = []
                for a in alts_combined:
                    anorm, aformer = prepare_name(a, mapped_type)
                    if anorm:
                        toks = remove_stopwords(anorm)
                        if toks:
                            alt_tokens.append(toks)
                    for af in aformer:
                        former.append(af)

                eu_raw = {k: v for k, v in elem.attrib.items() if v}
                for sub in elem:
                    sub_tag = sub.tag.split("}")[-1]
                    sub_info = {k: v for k, v in sub.attrib.items() if v}
                    if sub.text and sub.text.strip():
                        sub_info["_text"] = sub.text.strip()
                    for sc in sub:
                        sc_tag = sc.tag.split("}")[-1]
                        sc_info = {k: v for k, v in sc.attrib.items() if v}
                        if sc.text and sc.text.strip():
                            sc_info["_text"] = sc.text.strip()
                        sub_info[sc_tag] = sc_info or (sc.text.strip() if sc.text else "")
                    if sub_tag not in eu_raw:
                        eu_raw[sub_tag] = sub_info or (sub.text.strip() if sub.text else "")
                    elif isinstance(eu_raw[sub_tag], list):
                        eu_raw[sub_tag].append(sub_info or (sub.text.strip() if sub.text else ""))
                    else:
                        eu_raw[sub_tag] = [eu_raw[sub_tag], sub_info or (sub.text.strip() if sub.text else "")]

                eu_identifications: List[Dict[str, Any]] = []
                for id_el in elem.findall(".//{*}identification"):
                    num = (id_el.attrib.get("number") or id_el.attrib.get("latinNumber") or "").strip()
                    if num:
                        eu_identifications.append({
                            "type": id_el.attrib.get("identificationTypeCode", "other"),
                            "idNumber": num,
                            "country": id_el.attrib.get("countryIso2Code", ""),
                        })

                eu_bdate_raw = eu_raw.get("birthdate")
                eu_bdate_items = eu_bdate_raw if isinstance(eu_bdate_raw, list) else ([eu_bdate_raw] if isinstance(eu_bdate_raw, dict) else [])
                eu_dobs = []
                for bd in eu_bdate_items:
                    if isinstance(bd, dict):
                        val = bd.get("birthdate") or bd.get("year")
                        if val and str(val).strip():
                            eu_dobs.append(str(val).strip())
                raw_dict = {
                    "name": primary_name,
                    "entityType": mapped_type,
                    "sourceList": "eu_csl",
                    "source": "eu_csl",
                    "sourceID": logical_id,
                    "person": (
                        {"name": norm_primary, "altNames": alts_combined, **({"birthDate": eu_dobs[0]} if eu_dobs else {})}
                        if mapped_type == "person" else None
                    ),
                    "business": {"name": norm_primary, "altNames": alts_combined} if mapped_type == "business" else None,
                    "aircraft": {"name": norm_primary, "altNames": alts_combined} if mapped_type == "aircraft" else None,
                    "vessel": {"name": norm_primary, "altNames": alts_combined} if mapped_type == "vessel" else None,
                    "organization": None,
                    "addresses": [],
                    "identifications": eu_identifications,
                    "sourceData": {
                        "logicalId": logical_id,
                        "name": primary_name,
                        "program": ["EU-SANCTIONS"],
                        "remark": eu_raw.get("remark", ""),
                        "publicationUrl": eu_raw.get("publicationUrl", ""),
                        **({"birthDates": eu_dobs} if eu_dobs else {}),
                    },
                    "raw_fields": eu_raw,
                }

                all_ids = extract_identifiers(ET.tostring(elem, encoding="utf-8").decode("utf-8", errors="ignore"), logical_id)
                for ident_obj in eu_identifications:
                    num = str(ident_obj.get("idNumber") or "").strip().lower()
                    if num:
                        all_ids.add(num)
                        all_ids.add(re.sub(r"[^\w]", "", num))

                records.append(
                    EntityRecord(
                        source="eu_csl",
                        source_id=logical_id,
                        name=primary_name,
                        entity_type=mapped_type,
                        prepared_name=norm_name,
                        primary_tokens=remove_stopwords(norm_name),
                        alt_tokens_list=alt_tokens,
                        historical_tokens_list=[remove_stopwords(f) for f in former if f],
                        raw_entity=raw_dict,
                        identifiers=all_ids,
                    )
                )
                elem.clear()
        return records, list_hash
    except SourceLoadError:
        raise
    except Exception as e:
        raise SourceLoadError(f'Source parse failed: {e}') from e


def load_un_csl(path: Path) -> Tuple[List[EntityRecord], str]:
    if not path.is_file():
        return [], ""
    raw_bytes = path.read_bytes()
    list_hash = hashlib.sha256(raw_bytes).hexdigest()
    records: List[EntityRecord] = []

    try:
        tree = ET.parse(path)
        root = tree.getroot()
        if root.tag.split('}')[-1] not in ['CONSOLIDATED_LIST', 'CONSOLIDATED']:
            raise SourceLoadError(f'un_csl: Unexpected root tag {root.tag}')
        for item in root.iter():
            tag = item.tag.split("}")[-1]
            if tag in ["INDIVIDUAL", "ENTITY"]:
                data_id = item.findtext("DATAID", "") or item.findtext(".//DATAID", "")
                first_name = item.findtext("FIRST_NAME", "") or item.findtext(".//FIRST_NAME", "") or ""
                second_name = item.findtext("SECOND_NAME", "") or item.findtext(".//SECOND_NAME", "") or ""
                third_name = item.findtext("THIRD_NAME", "") or item.findtext(".//THIRD_NAME", "") or ""
                fourth_name = item.findtext("FOURTH_NAME", "") or item.findtext(".//FOURTH_NAME", "") or ""
                full_name = " ".join(filter(None, [first_name, second_name, third_name, fourth_name])).strip()

                raw_aliases = []
                orig_script_val = (item.findtext("NAME_ORIGINAL_SCRIPT", "") or item.findtext(".//NAME_ORIGINAL_SCRIPT", "") or "").strip()
                if orig_script_val:
                    raw_aliases.append(orig_script_val)
                for alias_node in item.iter():
                    if alias_node.tag.split("}")[-1] in ["INDIVIDUAL_ALIAS", "ENTITY_ALIAS"]:
                        alias_name = alias_node.findtext("ALIAS_NAME", "") or ""
                        if alias_name:
                            raw_aliases.append(alias_name)
                mapped_type = "person" if tag == "INDIVIDUAL" else "business"

                # Load-time splitting
                name_parts = split_alias_parts(full_name)
                norm_primary = name_parts[0] if name_parts else full_name
                extra_alts = name_parts[1:] if len(name_parts) > 1 else []

                alts_seen = set()
                alts_combined = []

                for ea in extra_alts:
                    if ea and ea.lower() != norm_primary.lower() and ea not in alts_seen:
                        alts_seen.add(ea)
                        alts_combined.append(ea)

                for a in raw_aliases:
                    for part in split_alias_parts(a):
                        if part and part.lower() != norm_primary.lower() and part not in alts_seen:
                            alts_seen.add(part)
                            alts_combined.append(part)

                norm_name, former = prepare_name(norm_primary, mapped_type)
                alt_tokens: List[List[str]] = []
                for a in alts_combined:
                    anorm, aformer = prepare_name(a, mapped_type)
                    if anorm:
                        toks = remove_stopwords(anorm)
                        if toks:
                            alt_tokens.append(toks)
                    for af in aformer:
                        former.append(af)

                source_id = f"UN-{data_id}"
                un_raw = {}
                for sub in item:
                    sub_tag = sub.tag.split("}")[-1]
                    sub_children = {}
                    for sc in sub:
                        sc_tag = sc.tag.split("}")[-1]
                        if sc.text and sc.text.strip():
                            sub_children[sc_tag] = sc.text.strip()
                    val = sub_children if sub_children else (sub.text.strip() if sub.text else "")
                    if val:
                        if sub_tag not in un_raw:
                            un_raw[sub_tag] = val
                        elif isinstance(un_raw[sub_tag], list):
                            un_raw[sub_tag].append(val)
                        else:
                            un_raw[sub_tag] = [un_raw[sub_tag], val]

                un_dob_raw = un_raw.get("INDIVIDUAL_DATE_OF_BIRTH")
                un_dob_items = un_dob_raw if isinstance(un_dob_raw, list) else ([un_dob_raw] if isinstance(un_dob_raw, dict) else [])
                un_dobs = []
                for bd in un_dob_items:
                    if isinstance(bd, dict):
                        for dk in ("DATE", "YEAR", "NOTE"):
                            val = bd.get(dk)
                            if val and str(val).strip():
                                un_dobs.append(str(val).strip())
                                break
                raw_dict = {
                    "name": full_name,
                    "entityType": mapped_type,
                    "sourceList": "un_csl",
                    "source": "un_csl",
                    "sourceID": source_id,
                    "person": (
                        {"name": norm_primary, "altNames": alts_combined, **({"birthDate": un_dobs[0]} if un_dobs else {})}
                        if mapped_type == "person" else None
                    ),
                    "business": {"name": norm_primary, "altNames": alts_combined} if mapped_type == "business" else None,
                    "aircraft": {"name": norm_primary, "altNames": alts_combined} if mapped_type == "aircraft" else None,
                    "vessel": {"name": norm_primary, "altNames": alts_combined} if mapped_type == "vessel" else None,
                    "organization": None,
                    "addresses": [],
                    "sourceData": {
                        "dataID": data_id,
                        "name": full_name,
                        "program": ["UN-SANCTIONS"],
                        "comments": un_raw.get("COMMENTS1", ""),
                        **({"birthDates": un_dobs} if un_dobs else {}),
                    },
                    "raw_fields": un_raw,
                }

                all_ids = extract_identifiers(ET.tostring(item, encoding="utf-8").decode("utf-8", errors="ignore"), source_id)

                records.append(
                    EntityRecord(
                        source="un_csl",
                        source_id=source_id,
                        name=full_name,
                        entity_type=mapped_type,
                        prepared_name=norm_name,
                        primary_tokens=remove_stopwords(norm_name),
                        alt_tokens_list=alt_tokens,
                        historical_tokens_list=[remove_stopwords(f) for f in former if f],
                        raw_entity=raw_dict,
                        identifiers=all_ids,
                    )
                )
        return records, list_hash
    except SourceLoadError:
        raise
    except Exception as e:
        raise SourceLoadError(f'Source parse failed: {e}') from e


def load_source_ftm_entities(source_id: str, data_dir: Optional[Path] = None, store: Optional[Any] = None) -> List[Any]:
    """Load any supported source (sanctions lists, India MHA x3, aviation, FATF) as FollowTheMoney EntityProxy objects."""
    import os
    from modules.common.paths import get_lists_dir
    from modules.ftm.bridge import entity_record_to_ftm_proxies
    from modules.ftm.mappers import (
        map_aviation_record_to_ftm,
        map_fatf_record_to_ftm,
        map_india_mha_entity_to_ftm,
    )

    sid = (source_id or "").strip().lower()
    if data_dir is not None:
        raw_dir = Path(data_dir)
    elif os.environ.get("NAUGHTY_RAW_DIR"):
        raw_dir = Path(os.environ["NAUGHTY_RAW_DIR"])
    else:
        raw_dir = get_lists_dir()
    proxies: List[Any] = []

    list_loaders_map = {
        "us_ofac": ("us_ofac_sdn.csv", load_ofac_sdn),
        "us_csl": ("us_csl.csv", load_us_csl),
        "uk_csl": ("uk_csl.csv", load_uk_csl),
        "eu_csl": ("eu_csl.xml", load_eu_csl),
        "un_csl": ("un_csl.xml", load_un_csl),
    }
    if sid in list_loaders_map:
        fname, fn = list_loaders_map[sid]
        recs, _ = fn(raw_dir / fname)
        for r in recs:
            proxies.extend(entity_record_to_ftm_proxies(r))
    elif sid in ("in_mha_first_schedule", "in_mha_fourth_schedule", "in_mha_unlawful_assoc"):
        from modules.india.client import IndiaClient
        ic = IndiaClient()
        bucket_map = {
            "in_mha_first_schedule": ic.first_schedule,
            "in_mha_fourth_schedule": ic.fourth_schedule,
            "in_mha_unlawful_assoc": ic.unlawful_associations,
        }
        for ent in (bucket_map[sid] or {}).get("entities", []):
            proxies.extend(map_india_mha_entity_to_ftm(ent, sid))
    elif sid in ("bis_aircraft", "eu_air_safety", "faa_iasa"):
        from modules.aviation.client import AviationClient
        ac = AviationClient()
        if sid == "bis_aircraft":
            for rec in (ac.bis_data or {}).get("active", []):
                proxies.extend(map_aviation_record_to_ftm(rec, sid))
        elif sid == "eu_air_safety":
            for annex_k in ("annex_a", "annex_b"):
                for rec in (ac.eu_data or {}).get(annex_k, []):
                    proxies.extend(map_aviation_record_to_ftm(rec, sid))
        else:
            faa_items = (ac.faa_data or {}).get("countries") or (ac.faa_data or {}).get("cat2_countries") or (ac.faa_data or {}).get("cat1_countries") or []
            for rec in faa_items:
                if isinstance(rec, str):
                    rec = {"country": rec, "category": "2" if rec in ((ac.faa_data or {}).get("cat2_countries") or []) else "1"}
                proxies.extend(map_aviation_record_to_ftm(rec, sid))
    elif sid == "fatf":
        from modules.fatf.client import BLACK_LIST, FATF_STATEMENT_DATE, GREY_LIST
        for c in (BLACK_LIST or []):
            name = c.get("country") if isinstance(c, dict) else str(c)
            if name:
                proxies.extend(map_fatf_record_to_ftm(name, "High-Risk (Black List)", FATF_STATEMENT_DATE))
        for c in (GREY_LIST or []):
            name = c.get("country") if isinstance(c, dict) else str(c)
            if name:
                proxies.extend(map_fatf_record_to_ftm(name, "Increased Monitoring (Grey List)", FATF_STATEMENT_DATE))
    else:
        raise ValueError(f"Unsupported FtM source_id: {source_id}")

    if store is not None and proxies:
        store.upsert_entities(proxies, dataset=sid)
    return proxies
