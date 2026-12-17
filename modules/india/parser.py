"""Parsers for Ministry of Home Affairs (MHA), Government of India UAPA lists:
1. First Schedule: Terrorist Organisations (Section 35) - PDF
2. Fourth Schedule: Terrorist Individuals (Section 35) - HTML/paginated
3. Unlawful Associations: Section 3 UAPA - HTML/paginated
"""

from datetime import datetime
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from pypdf import PdfReader

logger = logging.getLogger(__name__)

NOT_STATED = "Not stated by publisher"


def _normalize_date_str(raw: str) -> Optional[str]:
    """Normalize a date string to YYYY-MM-DD, or return None."""
    s = re.sub(r"\s+", " ", (raw or "").strip()).rstrip(".,;")
    if not s:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        try:
            datetime.strptime(s, "%Y-%m-%d")
            return s
        except ValueError:
            return None
    s_clean = s.replace(",", "")
    for fmt in ("%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y", "%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(s_clean, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _extract_date_from_text(text: str) -> Optional[str]:
    """Extract the most relevant 'as on' / 'updated on' / notification date from text."""
    if not text:
        return None
    for cue in (
        r"(?:updated\s+on|last\s+updated|as\s+on)\s*[:\-]?\s*(\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{4}|\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}|[A-Za-z]{3,9}\s+\d{1,2},\s+\d{4})",
    ):
        matches = re.findall(cue, text, re.I)
        parsed = [d for m in matches if (d := _normalize_date_str(m))]
        if parsed:
            return max(parsed)

    notif_matches = re.findall(
        r"\bdated\s*[:\-]?\s*(\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{4}|\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}|[A-Za-z]{3,9}\s+\d{1,2},\s+\d{4})",
        text,
        re.I,
    )
    parsed_notif = [d for m in notif_matches if (d := _normalize_date_str(m))]
    if parsed_notif:
        return max(parsed_notif)
    return None


def _extract_date_from_pdf(reader: PdfReader, full_text: str) -> str:
    """Extract publication date from PDF text or PDF metadata."""
    text_date = _extract_date_from_text(full_text)
    if text_date:
        return text_date
    meta = getattr(reader, "metadata", None) or {}
    for key in ("/ModDate", "/CreationDate"):
        val = str(meta.get(key) or "")
        m = re.search(r"D:(\d{4})(\d{2})(\d{2})", val)
        if m:
            cand = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
            if _normalize_date_str(cand):
                return cand
    return NOT_STATED


def _extract_date_from_html(content: str) -> str:
    """Extract publication / updated date from MHA HTML or JSON content."""
    if not content:
        return NOT_STATED
    m_time = re.search(
        r"(?:Updated\s+On\s*:?\s*|(?:class|id)=[\"'][^\"']*last-updated[^\"']*[\"'][^>]*>)\s*(?:<[^>]+>\s*){0,3}?<time[^>]*datetime=[\"'](\d{4}-\d{2}-\d{2})",
        content,
        re.I | re.S,
    )
    if m_time:
        d = _normalize_date_str(m_time.group(1))
        if d:
            return d
    stripped = re.sub(r"<[^>]+>", " ", content)
    stripped = re.sub(r"\s+", " ", stripped)
    text_date = _extract_date_from_text(stripped)
    if text_date:
        return text_date
    return NOT_STATED

def _resolve_india_file(filename: str) -> Path:
    """Resolve an India MHA file dynamically: active downloaded lists dir first, then seed."""
    try:
        from modules.common.paths import get_lists_dir, get_seed_data_dir
        active = get_lists_dir() / "india" / filename
        if active.is_file() and active.stat().st_size > 0:
            return active
        seed = get_seed_data_dir() / "india" / filename
        if seed.is_file():
            return seed
    except (ImportError, OSError) as exc:
        logger.debug("India file path fallback for %s: %s", filename, exc)
    return Path(__file__).resolve().parent.parent.parent / "data" / "india" / filename


def _resolve_india_data_dir() -> Path:
    try:
        from modules.common.paths import get_lists_dir, get_seed_data_dir
        p = get_lists_dir() / "india"
        if p.is_dir() and any(p.iterdir()):
            return p
        seed = get_seed_data_dir() / "india"
        if seed.is_dir():
            return seed
    except (ImportError, OSError) as exc:
        logger.debug("India data dir fallback: %s", exc)
    return Path(__file__).resolve().parent.parent.parent / "data" / "india"

DATA_DIR = _resolve_india_data_dir()

SOURCES = {
    "first_schedule": {
        "local_file": DATA_DIR / "first_schedule.pdf",
        "url": "https://www.mha.gov.in/files/documents/List46TerroristOrganisationsWebsite.pdf",
    },
    "fourth_schedule": {
        "local_file": DATA_DIR / "fourth_schedule_all_pages.html",
        "fallback_json": DATA_DIR / "individuals_all.json",
        "url": "https://www.mha.gov.in/individuals-terrorists-fourth-schedule-unlawful-activities-prevention-act",
    },
    "unlawful_associations": {
        "local_file": DATA_DIR / "unlawful_associations_all_pages.html",
        "fallback_json": DATA_DIR / "unlawful_associations_all.json",
        "url": "https://www.mha.gov.in/unlawful-associations-section3-unlawful-activities-prevention-act-1967",
    },
}

CLEAN_BOILERPLATE_RE = re.compile(
    r"\s*(and all its manifestations and front Organisations?|"
    r"all its formations and front Organisations?|"
    r"all its manifestations and front organisations?|"
    r"and all its manifestations|"
    r"all its manifestations\.?|"
    r", all its formations and front Organizations\.?|"
    r"and front organisations\.?)\s*$",
    re.IGNORECASE,
)

ACRONYM_RE = re.compile(r"\((?P<acronym>[A-Z0-9\-/]{2,})\)")


def extract_acronyms_and_clean(name: str) -> tuple[str, list[str]]:
    """Extract acronyms like (TRF), (PAFF), (SBN) and clean name."""
    acronyms = ACRONYM_RE.findall(name)
    cleaned = ACRONYM_RE.sub("", name).strip()
    return cleaned, [a for a in acronyms if a]


def parse_first_schedule(pdf_path: Optional[Path] = None) -> Dict[str, Any]:
    """Parse First Schedule (Terrorist Organisations under UAPA Section 35).
    Returns:
      {
        "status": "OK" | "FAILED",
        "error": Optional[str],
        "publication_date": str,
        "last_good_date": str,
        "entities": [ ... ]
      }
    """
    path = pdf_path or _resolve_india_file("first_schedule.pdf")
    last_good_date = NOT_STATED

    if not path.is_file():
        logger.warning(f"First Schedule PDF not found at {path}")
        return {
            "status": "FAILED",
            "error": f"File not found: {path}",
            "publication_date": last_good_date,
            "last_good_date": last_good_date,
            "entities": [],
        }

    entities: List[Dict[str, Any]] = []

    try:
        reader = PdfReader(str(path))
        full_text = "\n".join(page.extract_text() or "" for page in reader.pages)
        last_good_date = _extract_date_from_pdf(reader, full_text)

        # Parse numbered rows: 1. Babbar Khalsa ...
        lines = full_text.splitlines()
        raw_items: List[tuple[int, str]] = []
        cur_num: Optional[int] = None
        cur_text: List[str] = []

        for line in lines:
            line_str = line.strip()
            if not line_str:
                continue
            m = re.match(r"^(\d+)\.\s*(.*)", line_str)
            if m:
                if cur_num is not None:
                    raw_items.append((cur_num, " ".join(cur_text).strip()))
                cur_num = int(m.group(1))
                cur_text = [m.group(2)]
            elif cur_num is not None:
                if (
                    not line_str.startswith("***")
                    and "LIST OF ORGANISATIONS" not in line_str
                    and "SCHEDULE OF THE ACT" not in line_str
                    and "Name of Terrorist Organization" not in line_str
                ):
                    cur_text.append(line_str)

        if cur_num is not None:
            raw_items.append((cur_num, " ".join(cur_text).strip()))

        for num, raw_name in raw_items:
            # Entry 33 is the generic reference to UN list (handled by UN CSL)
            if num == 33 and "UN Prevention and Suppression" in raw_name:
                continue

            # Strip trailing boilerplate
            clean_row = CLEAN_BOILERPLATE_RE.sub("", raw_name).strip().rstrip(".")

            # Special split handling for sub-groups and fronts
            if num == 5:
                # Lashkar-E-Taiba/Pasban-E-Ahle Hadis/ The Resistance Front
                # Lashkar-E-Taiba with aliases Pasban-E-Ahle Hadis, The Resistance Front
                # Also treat The Resistance Front as front entity with parent Lashkar-E-Taiba
                entities.append({
                    "id": f"IN-UAPA-ORG-{num}",
                    "schema": "Organization",
                    "authority_id": str(num),
                    "name": "Lashkar-E-Taiba",
                    "aliases": ["Lashkar-e-Tayyiba", "Pasban-E-Ahle Hadis", "The Resistance Front", "TRF", "LeT"],
                    "parent_organization": None,
                    "schedule": "First Schedule (Terrorist Organisations)",
                    "source_url": SOURCES["first_schedule"]["url"],
                })
                # Front entity
                entities.append({
                    "id": f"IN-UAPA-ORG-{num}-TRF",
                    "schema": "Organization",
                    "authority_id": str(num),
                    "name": "The Resistance Front",
                    "aliases": ["TRF"],
                    "parent_organization": "Lashkar-E-Taiba",
                    "schedule": "First Schedule (Terrorist Organisations)",
                    "source_url": SOURCES["first_schedule"]["url"],
                })
                continue

            if num == 6:
                # Jaish-E-Mohammed/Tahreik-E-Furquan/ People's Anti -Fascist-Front (PAFF)
                entities.append({
                    "id": f"IN-UAPA-ORG-{num}",
                    "schema": "Organization",
                    "authority_id": str(num),
                    "name": "Jaish-E-Mohammed",
                    "aliases": ["Tahreik-E-Furquan", "Tahreik-E-Furqan", "People's Anti-Fascist-Front", "PAFF", "JeM"],
                    "parent_organization": None,
                    "schedule": "First Schedule (Terrorist Organisations)",
                    "source_url": SOURCES["first_schedule"]["url"],
                })
                entities.append({
                    "id": f"IN-UAPA-ORG-{num}-PAFF",
                    "schema": "Organization",
                    "authority_id": str(num),
                    "name": "People's Anti-Fascist-Front",
                    "aliases": ["PAFF"],
                    "parent_organization": "Jaish-E-Mohammed",
                    "schedule": "First Schedule (Terrorist Organisations)",
                    "source_url": SOURCES["first_schedule"]["url"],
                })
                continue

            if num == 38:
                # Islamic State / ... / Daish and ISKP
                entities.append({
                    "id": f"IN-UAPA-ORG-{num}-ISIL",
                    "schema": "Organization",
                    "authority_id": str(num),
                    "name": "Islamic State",
                    "aliases": [
                        "Islamic State of Iraq and Levant",
                        "Islamic State of Iraq and Syria",
                        "ISIL",
                        "ISIS",
                        "Daish",
                    ],
                    "parent_organization": None,
                    "schedule": "First Schedule (Terrorist Organisations)",
                    "source_url": SOURCES["first_schedule"]["url"],
                })
                entities.append({
                    "id": f"IN-UAPA-ORG-{num}-ISKP",
                    "schema": "Organization",
                    "authority_id": str(num),
                    "name": "Islamic State in Khorasan Province",
                    "aliases": [
                        "ISKP",
                        "ISIS Wilayat Khorasan",
                        "Islamic State of Iraq and the Sham- Khorasan",
                        "ISISK",
                    ],
                    "parent_organization": "Islamic State",
                    "schedule": "First Schedule (Terrorist Organisations)",
                    "source_url": SOURCES["first_schedule"]["url"],
                })
                continue

            # General entry: split on / or or
            parts = [p.strip() for p in re.split(r"\s*/\s*|\s+or\s+", clean_row) if p.strip()]
            primary_raw = parts[0]
            clean_primary, primary_acronyms = extract_acronyms_and_clean(primary_raw)

            aliases: List[str] = list(primary_acronyms)
            for extra in parts[1:]:
                clean_extra, extra_acronyms = extract_acronyms_and_clean(extra)
                if clean_extra and clean_extra not in aliases and clean_extra != clean_primary:
                    aliases.append(clean_extra)
                for ea in extra_acronyms:
                    if ea not in aliases:
                        aliases.append(ea)

            entities.append({
                "id": f"IN-UAPA-ORG-{num}",
                "schema": "Organization",
                "authority_id": str(num),
                "name": clean_primary,
                "aliases": aliases,
                "parent_organization": None,
                "schedule": "First Schedule (Terrorist Organisations)",
                "source_url": SOURCES["first_schedule"]["url"],
            })

    except Exception as e:
        logger.error(f"Error parsing First Schedule PDF {path}: {e}")
        return {
            "status": "FAILED",
            "error": str(e),
            "publication_date": last_good_date,
            "last_good_date": last_good_date,
            "entities": [],
        }

    for ent in entities:
        ent.setdefault("publication_date", last_good_date)

    return {
        "status": "OK",
        "error": None,
        "publication_date": last_good_date,
        "last_good_date": last_good_date,
        "entities": entities,
    }


def parse_fourth_schedule(html_path: Optional[Path] = None, allow_fallback: bool = True) -> Dict[str, Any]:
    """Parse Fourth Schedule (Terrorist Individuals under UAPA Section 35).
    Extracts individual names and aliases separated by '@'.
    Returns:
      {
        "status": "OK" | "FAILED",
        "error": Optional[str],
        "publication_date": str,
        "last_good_date": str,
        "entities": [ ... ]
      }
    """
    path = html_path or _resolve_india_file("fourth_schedule_all_pages.html")
    fallback = _resolve_india_file("individuals_all.json")
    last_good_date = NOT_STATED

    raw_records: List[str] = []

    if path.is_file():
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
            last_good_date = _extract_date_from_html(content)
            # If the file happens to be JSON (e.g. individuals_all.json)
            if content.strip().startswith("[") or content.strip().startswith("{"):
                try:
                    jdata = json.loads(content)
                    if isinstance(jdata, list):
                        raw_records = [str(x) for x in jdata if x]
                except (ValueError, TypeError) as exc:
                    logger.debug("India JSON parse fallback to HTML for %s: %s", path, exc)
            if not raw_records:
                matches = re.findall(
                    r'<div[^>]*class="[^"]*documentRecordTitle[^"]*"[^>]*>(.*?)</div>',
                    content,
                    re.DOTALL,
                )
                for m in matches:
                    clean_t = " ".join(re.sub(r"<[^>]+>", " ", m).split())
                    if clean_t and clean_t not in raw_records:
                        raw_records.append(clean_t)
        except Exception as e:
            logger.warning(f"Error reading {path}: {e}")

    # If raw_records has fewer than 50 entries, merge/fallback with full corpus
    if len(raw_records) < 50 and allow_fallback:
        all_pages = DATA_DIR / "fourth_schedule_all_pages.html"
        full_found: List[str] = []
        if all_pages.is_file():
            try:
                ap_content = all_pages.read_text(encoding="utf-8", errors="ignore")
                matches = re.findall(
                    r'<div[^>]*class="[^"]*documentRecordTitle[^"]*"[^>]*>(.*?)</div>',
                    ap_content,
                    re.DOTALL,
                )
                for m in matches:
                    clean_t = " ".join(re.sub(r"<[^>]+>", " ", m).split())
                    if clean_t and clean_t not in full_found:
                        full_found.append(clean_t)
            except OSError as exc:
                logger.warning("Failed reading %s: %s", all_pages, exc)
        if len(full_found) < 50 and fallback.is_file():
            try:
                fb_data = json.load(fallback.open(encoding="utf-8"))
                for fb in fb_data:
                    if fb not in full_found:
                        full_found.append(fb)
            except (OSError, ValueError) as exc:
                logger.warning("Failed reading fallback %s: %s", fallback, exc)
        if full_found:
            for r in raw_records:
                if r not in full_found:
                    full_found.insert(0, r)
            raw_records = full_found

    if not raw_records:
        return {
            "status": "FAILED",
            "error": f"No records found in {path} or fallback",
            "publication_date": last_good_date,
            "last_good_date": last_good_date,
            "entities": [],
        }

    entities: List[Dict[str, Any]] = []

    # Load official registry to look up authoritative serial numbers rather than calculating len - i
    registry_file = DATA_DIR / "fourth_schedule_registry.json"
    registry_by_raw: Dict[str, int] = {}
    registry_by_primary: Dict[str, int] = {}
    if registry_file.is_file():
        try:
            with open(registry_file, "r", encoding="utf-8") as rf:
                reg_data = json.load(rf)
                for entry in reg_data:
                    registry_by_raw[entry["raw_title"].strip()] = entry["sno"]
                    registry_by_primary[entry["primary"].strip().lower()] = entry["sno"]
        except Exception as e:
            logger.warning(f"Error reading fourth_schedule_registry.json: {e}")

    total_records = len(raw_records)
    for i, row in enumerate(raw_records):
        parts = [p.strip().rstrip(".").strip() for p in row.split("@") if p.strip()]
        if not parts:
            continue
        primary = parts[0]
        aliases = [p for p in parts[1:] if p and p != primary]

        # Use authoritative serial number from official registry
        mha_sno = (
            registry_by_raw.get(row.strip())
            or registry_by_primary.get(primary.strip().lower())
            or (total_records - i)
        )

        entities.append({
            "id": f"IN-UAPA-IND-{mha_sno}",
            "schema": "Person",
            "authority_id": str(mha_sno),
            "name": primary,
            "aliases": aliases,
            "parent_organization": None,
            "schedule": "Fourth Schedule (Terrorist Individuals)",
            "source_url": SOURCES["fourth_schedule"]["url"],
        })

    for ent in entities:
        ent.setdefault("publication_date", last_good_date)

    return {
        "status": "OK",
        "error": None,
        "publication_date": last_good_date,
        "last_good_date": last_good_date,
        "entities": entities,
    }


def parse_unlawful_associations(html_path: Optional[Path] = None, allow_fallback: bool = True) -> Dict[str, Any]:
    """Parse Unlawful Associations under Section 3 of UAPA.
    Applies splitting for sub-groups, fronts, and wings:
      - Meitei Extremist Organizations of Manipur (PLA, RPF, UNLF, MPA, PREPAK, Red Army, KCP, KYKL, CorCom, ASUK)
      - Popular Front of India (PFI) and its associates/affiliates/fronts (CFI, RIF, etc.)
      - JKPL factions
    Returns:
      {
        "status": "OK" | "FAILED",
        "error": Optional[str],
        "publication_date": str,
        "last_good_date": str,
        "entities": [ ... ]
      }
    """
    path = html_path or _resolve_india_file("unlawful_associations_all_pages.html")
    fallback = _resolve_india_file("unlawful_associations_all.json")
    last_good_date = NOT_STATED

    raw_records: List[str] = []

    if path.is_file():
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
            last_good_date = _extract_date_from_html(content)
            matches = re.findall(
                r'<div[^>]*class="[^"]*documentRecordTitle[^"]*"[^>]*>(.*?)</div>',
                content,
                re.DOTALL,
            )
            for m in matches:
                clean_t = " ".join(re.sub(r"<[^>]+>", " ", m).split())
                if clean_t and clean_t not in raw_records:
                    raw_records.append(clean_t)
        except Exception as e:
            logger.warning(f"Error reading {path}: {e}")

    if len(raw_records) < 20 and allow_fallback:
        all_pages = DATA_DIR / "unlawful_associations_all_pages.html"
        full_found: List[str] = []
        if all_pages.is_file():
            try:
                ap_content = all_pages.read_text(encoding="utf-8", errors="ignore")
                matches = re.findall(
                    r'<div[^>]*class="[^"]*documentRecordTitle[^"]*"[^>]*>(.*?)</div>',
                    ap_content,
                    re.DOTALL,
                )
                for m in matches:
                    clean_t = " ".join(re.sub(r"<[^>]+>", " ", m).split())
                    if clean_t and clean_t not in full_found:
                        full_found.append(clean_t)
            except OSError as exc:
                logger.warning("Failed reading %s: %s", all_pages, exc)
        if len(full_found) < 20 and fallback.is_file():
            try:
                fb_data = json.load(fallback.open(encoding="utf-8"))
                for fb in fb_data:
                    if fb not in full_found:
                        full_found.append(fb)
            except (OSError, ValueError) as exc:
                logger.warning("Failed reading fallback %s: %s", fallback, exc)
        if full_found:
            for r in raw_records:
                if r not in full_found:
                    full_found.insert(0, r)
            raw_records = full_found

    if not raw_records:
        return {
            "status": "FAILED",
            "error": f"No records found in {path} or fallback",
            "publication_date": last_good_date,
            "last_good_date": last_good_date,
            "entities": [],
        }

    entities: List[Dict[str, Any]] = []

    for idx, row in enumerate(raw_records, 1):
        clean_row = CLEAN_BOILERPLATE_RE.sub("", row).strip().rstrip(".")

        # Case 1: Meitei Extremist Organizations of Manipur
        if "Meitei Extremist Organization" in clean_row or "CorCom" in clean_row:
            # Parent entity
            entities.append({
                "id": f"IN-UAPA-ASSOC-{idx}-MEITEI",
                "schema": "Organization",
                "authority_id": str(idx),
                "name": "Meitei Extremist Organizations",
                "aliases": ["Meitei Extremist Organization of Manipur"],
                "parent_organization": None,
                "schedule": "Unlawful Associations (Section 3)",
                "source_url": SOURCES["unlawful_associations"]["url"],
            })

            # Sub-groups and wings per S.O. 4899(E)
            meitei_groups = [
                ("Peoples' Liberation Army", ["PLA"], "Peoples' Liberation Army (PLA)"),
                ("Revolutionary Peoples' Front", ["RPF"], "Revolutionary Peoples' Front (RPF)"),
                ("United National Liberation Front", ["UNLF"], "United National Liberation Front (UNLF)"),
                ("Manipur Peoples' Army", ["MPA"], "Manipur Peoples' Army (MPA)"),
                ("Peoples' Revolutionary Party of Kangleipak", ["PREPAK"], "Peoples' Revolutionary Party of Kangleipak (PREPAK)"),
                ("Red Army", [], "Red Army"),
                ("Kangleipak Communist Party", ["KCP"], "Kangleipak Communist Party (KCP)"),
                ("Kanglei Yaol Kanba Lup", ["KYKL"], "Kanglei Yaol Kanba Lup (KYKL)"),
                ("Coordination Committee", ["CorCom"], "Coordination Committee (CorCom)"),
                ("Alliance for Socialist Unity Kangleipak", ["ASUK"], "Alliance for Socialist Unity Kangleipak (ASUK)"),
            ]

            for sub_name, sub_aliases, sub_display in meitei_groups:
                entities.append({
                    "id": f"IN-UAPA-ASSOC-{idx}-{sub_name.replace(' ', '_')}",
                    "schema": "Organization",
                    "authority_id": str(idx),
                    "name": sub_name,
                    "aliases": sub_aliases + ([sub_display] if sub_display != sub_name else []),
                    "parent_organization": "Meitei Extremist Organizations",
                    "schedule": "Unlawful Associations (Section 3)",
                    "source_url": SOURCES["unlawful_associations"]["url"],
                })
            continue

        # Case 2: Popular Front of India (PFI) & fronts (S.O. 4560(E))
        if "Popular Front of India" in clean_row or "(PFI)" in clean_row:
            entities.append({
                "id": f"IN-UAPA-ASSOC-{idx}-PFI",
                "schema": "Organization",
                "authority_id": str(idx),
                "name": "Popular Front of India",
                "aliases": ["PFI"],
                "parent_organization": None,
                "schedule": "Unlawful Associations (Section 3)",
                "source_url": SOURCES["unlawful_associations"]["url"],
            })

            # Banned fronts/affiliates under S.O. 4560(E)
            pfi_fronts = [
                ("Campus Front of India", ["CFI"]),
                ("Rehab India Foundation", ["RIF"]),
                ("All India Imams Council", ["AIIC"]),
                ("National Confederation of Human Rights Organization", ["NCHRO"]),
                ("National Women's Front", ["NWF"]),
                ("Junior Front", []),
                ("Empower India Foundation", ["EIF"]),
                ("Rehab Foundation, Kerala", ["Rehab Foundation"]),
            ]

            for f_name, f_aliases in pfi_fronts:
                entities.append({
                    "id": f"IN-UAPA-ASSOC-{idx}-{f_name.replace(' ', '_')}",
                    "schema": "Organization",
                    "authority_id": str(idx),
                    "name": f_name,
                    "aliases": f_aliases,
                    "parent_organization": "Popular Front of India",
                    "schedule": "Unlawful Associations (Section 3)",
                    "source_url": SOURCES["unlawful_associations"]["url"],
                })
            continue

        # Case 3: JKPL factions
        if "Jammu and Kashmir Peoples League" in clean_row or "JKPL" in clean_row:
            jkpl_factions = [
                ("JKPL (Mukhtar Ahmed Waza)", ["Jammu and Kashmir Peoples League (Mukhtar Ahmed Waza)"]),
                ("JKPL (Bashir Ahmad Tota)", ["Jammu and Kashmir Peoples League (Bashir Ahmad Tota)"]),
                (
                    "JKPL (Ghulam Mohammad Khan @Sopori)",
                    [
                        "Jammu and Kashmir Peoples Political League",
                        "JKPL (Ghulam Mohammad Khan Sopori)",
                    ],
                ),
                ("JKPL (Aziz Sheikh)", ["Jammu and Kashmir Peoples League (Aziz Sheikh)"]),
            ]
            for fac_name, fac_aliases in jkpl_factions:
                entities.append({
                    "id": f"IN-UAPA-ASSOC-{idx}-{fac_name.replace(' ', '_')[:30]}",
                    "schema": "Organization",
                    "authority_id": str(idx),
                    "name": fac_name,
                    "aliases": fac_aliases,
                    "parent_organization": "Jammu and Kashmir Peoples League",
                    "schedule": "Unlawful Associations (Section 3)",
                    "source_url": SOURCES["unlawful_associations"]["url"],
                })
            continue

        # Default: clean acronym and name
        clean_name, acronyms = extract_acronyms_and_clean(clean_row)
        entities.append({
            "id": f"IN-UAPA-ASSOC-{idx}",
            "schema": "Organization",
            "authority_id": str(idx),
            "name": clean_name,
            "aliases": acronyms,
            "parent_organization": None,
            "schedule": "Unlawful Associations (Section 3)",
            "source_url": SOURCES["unlawful_associations"]["url"],
        })

    for ent in entities:
        ent.setdefault("publication_date", last_good_date)

    return {
        "status": "OK",
        "error": None,
        "publication_date": last_good_date,
        "last_good_date": last_good_date,
        "entities": entities,
    }
