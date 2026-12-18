"""
Master Source Management & List Refresh Engine for Naughty or not.
Implements RFC / SPEC requirements for T8-1:
- config/sources.yaml single source of truth
- Real refresh with atomic swap & 3-version archive
- Closure keyword detection & HTTP 410 handling
- Safe URL relocation & allowed_domains enforcement
- Staleness tracking by last_verified_at vs max_age_days
- source_events audit logging in SQLite
"""

import csv
csv.field_size_limit(max(csv.field_size_limit(), 50 * 1024 * 1024))
from datetime import datetime, timezone, timedelta
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import urllib.parse
import urllib.request
import defusedxml.ElementTree as ET
from defusedxml.common import DefusedXmlException
import requests
import yaml

from modules.common.paths import (
    get_app_data_dir,
    get_lists_dir,
    get_seed_data_dir,
    get_index_db_path,
)

logger = logging.getLogger(__name__)

# Native Windows certificate store injection via truststore
try:
    import truststore
    truststore.inject_into_ssl()
    logger.info("truststore successfully injected into ssl context.")
except Exception as _t_ex:
    logger.debug("truststore not injected: %s", _t_ex)

USER_AGENT = "ClearanceCheck/1.2.3 (+compliance contact)"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_CHALLENGE_MARKERS = (
    b"cf-browser-verification",
    b"challenge-platform",
    b"g-recaptcha",
    b"hcaptcha",
    b"turnstile",
    b"<title>just a moment",
    b"verify you are human",
    b"please enable cookies",
)


def _is_bot_challenge(sample: bytes) -> bool:
    low = sample[:8192].lower()
    return any(m in low for m in _CHALLENGE_MARKERS)

# State constants
STATE_OK = "OK"
STATE_OFFLINE_NOTE = "OFFLINE_NOTE"
STATE_UPDATE_REJECTED = "UPDATE_REJECTED"
STATE_ADDRESS_CHANGED = "ADDRESS_CHANGED"
STATE_STALE = "STALE"
STATE_CLOSED_SUSPECTED = "CLOSED_SUSPECTED"
STATE_FAILED_NO_COPY = "FAILED_NO_COPY"
STATE_UPDATE_NEEDS_HELP = "UPDATE_NEEDS_HELP"
STATE_UPDATE_DUE_REVIEW = "UPDATE_DUE_REVIEW"
STATE_UPDATE_HELD = "UPDATE_HELD"
STATE_NOT_CHECKED = "NOT_CHECKED"


# Default closure keywords
DEFAULT_CLOSURE_KEYWORDS = [
    "no longer being updated",
    "no longer updated",
    "has closed",
    "closed on",
    "replaced by",
    "superseded",
    "withdrawn",
    "archived",
    "discontinued",
    "moved to",
]


def check_fatf_plenary_status(last_verified_str: str, current_time: Optional[datetime] = None) -> Tuple[bool, str]:
    """
    FATF Plenary calendar rule:
    Plenaries take place in February, June, and October (typically concluding around the 25th).
    - Once a plenary has concluded, 'Update due' stays active until a newer official
      republication is loaded (no 30-day expiry).
    - Between plenaries (once verified after the most recent plenary):
      returns (False, "Current (between FATF plenaries)")
    """
    now = current_time or datetime.now(timezone.utc)
    year = now.year

    plenary_dates = sorted([
        datetime(year - 1, 10, 25, tzinfo=timezone.utc),
        datetime(year, 2, 25, tzinfo=timezone.utc),
        datetime(year, 6, 25, tzinfo=timezone.utc),
        datetime(year, 10, 25, tzinfo=timezone.utc),
    ], reverse=True)

    last_v = None
    if last_verified_str:
        try:
            if len(last_verified_str) == 10:
                last_v = datetime.strptime(last_verified_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            else:
                last_v = datetime.fromisoformat(last_verified_str.replace("Z", "+00:00"))
        except (ValueError, TypeError) as exc:
            logger.debug("Invalid last_verified timestamp %r: %s", last_verified_str, exc)

    for p_date in plenary_dates:
        if now >= p_date:
            if not last_v or last_v < p_date:
                return True, "Update due: FATF Plenary concluded; awaiting newer official republication."
            break

    return False, "Current (between FATF plenaries)"


def get_sources_config_path() -> Path:
    """Resolve path to config/sources.yaml."""
    base = Path(__file__).resolve().parent.parent.parent
    cfg = base / "config" / "sources.yaml"
    if not cfg.is_file():
        cfg = get_app_data_dir() / "config" / "sources.yaml"
    return cfg


def load_sources_registry() -> Dict[str, Any]:
    """Load sources registry from config/sources.yaml and normalize ordered routes."""
    cfg_path = get_sources_config_path()
    if not cfg_path.is_file():
        logger.error(f"Sources config not found at {cfg_path}")
        return {}
    with open(cfg_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    raw = data.get("sources", {})
    if isinstance(raw, list):
        reg = {s["id"]: s for s in raw if isinstance(s, dict) and "id" in s}
    else:
        reg = raw

    for _sid, spec in reg.items():
        if not isinstance(spec, dict):
            continue
        routes = spec.get("routes")
        if isinstance(routes, list) and routes:
            if not spec.get("candidate_urls"):
                spec["candidate_urls"] = [r["url"] for r in routes if isinstance(r, dict) and r.get("url")]
        elif spec.get("candidate_urls"):
            synth = []
            for idx, u in enumerate(spec["candidate_urls"]):
                synth.append({"role": "primary" if idx == 0 else "mirror", "url": u})
            spec["routes"] = synth
    return reg


def get_source_check_interval_hours() -> int:
    """Get configured refresh check interval in hours from config/sources.yaml (default 24)."""
    cfg_path = get_sources_config_path()
    if cfg_path.is_file():
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            return int(data.get("check_interval_hours", 24))
        except (ValueError, TypeError) as exc:
            logger.debug("Invalid last_verified timestamp %r: %s", last_verified_str, exc)
    return 24


def get_sources_state_file() -> Path:
    """Path to persisted sources_state.json in user data directory."""
    env_override = os.environ.get("CC_SOURCES_STATE_FILE")
    if env_override:
        p = Path(env_override)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    lists_dir = get_lists_dir()
    lists_dir.mkdir(parents=True, exist_ok=True)
    return lists_dir / "sources_state.json"


def get_admin_routes_file() -> Path:
    """Path to persisted admin_routes.json (approved domains & custom routes)."""
    return get_sources_state_file().parent / "admin_routes.json"


def load_admin_routes() -> Dict[str, Any]:
    """Load admin-approved publisher domains and per-source routes."""
    p = get_admin_routes_file()
    if not p.is_file():
        return {"approved_domains": {}, "routes": {}, "pinned_urls": {}, "rejected_urls": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("approved_domains", {})
            data.setdefault("routes", {})
            data.setdefault("pinned_urls", {})
            data.setdefault("rejected_urls", {})
            return data
    except Exception as exc:
        logger.warning("Failed to load admin_routes.json: %s", exc)
    return {"approved_domains": {}, "routes": {}, "pinned_urls": {}, "rejected_urls": {}}


def save_admin_routes(data: Dict[str, Any]) -> None:
    """Persist admin-approved publisher domains and per-source routes atomically."""
    p = get_admin_routes_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _extract_date_from_url(url: str) -> Optional[str]:
    """Extract YYYY-MM-DD date from a URL or filename (supports YYYY-MM-DD, DDMMYYYY, YYYYMMDD)."""
    u = str(url or "")
    m_iso = re.search(r"(20[1-3]\d)[-_](\d{2})[-_](\d{2})", u)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    for d_s, m_s, y_s in re.findall(r"(?<!\d)(\d{2})(\d{2})(20[1-3]\d)(?!\d)", u):
        d, mo, y = int(d_s), int(m_s), int(y_s)
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    for y_s, m_s, d_s in re.findall(r"(?<!\d)(20[1-3]\d)(\d{2})(\d{2})(?!\d)", u):
        y, mo, d = int(y_s), int(m_s), int(d_s)
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    return None


def _extract_links_from_html(html_text: str, base_url: str) -> List[Tuple[str, str]]:
    """Extract (absolute_url, anchor_text) pairs from HTML."""
    out: List[Tuple[str, str]] = []
    for m in re.finditer(r'<a\b[^>]*href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', html_text, re.IGNORECASE | re.DOTALL):
        raw_href = m.group(1).strip()
        anchor_txt = re.sub(r"<[^>]+>", " ", m.group(2)).strip()
        abs_url = urllib.parse.urljoin(base_url, raw_href)
        out.append((abs_url, anchor_txt))
    # Also capture bare hrefs that might not have standard </a> text
    for m in re.finditer(r'href=["\']([^"\'#]+)["\']', html_text, re.IGNORECASE):
        abs_url = urllib.parse.urljoin(base_url, m.group(1).strip())
        if all(u != abs_url for u, _ in out):
            out.append((abs_url, ""))
    return out


def discover_candidate_urls(
    source_id: str,
    spec: Dict[str, Any],
    allowed_domains: List[str],
    initial_pages: Optional[Dict[str, str]] = None,
) -> List[str]:
    """
    Discover candidate download URLs from landing page(s) and one level of
    same-domain linked pages on allowed_domains. Ranked by best match.
    """
    from modules.common.http_client import safe_http_get

    landing_pages: List[str] = []
    if spec.get("landing_page"):
        landing_pages.append(spec["landing_page"])
    for r in spec.get("routes", []):
        if isinstance(r, dict) and isinstance(r.get("discovery"), dict):
            pg = r["discovery"].get("page")
            if pg and pg not in landing_pages:
                landing_pages.append(pg)

    patterns: List[str] = []
    if spec.get("discovery"):
        patterns.append(spec["discovery"])
    for r in spec.get("routes", []):
        if isinstance(r, dict) and isinstance(r.get("discovery"), dict):
            pat = r["discovery"].get("pattern")
            if pat and pat not in patterns:
                patterns.append(pat)

    expected_fmt = str(spec.get("expected", {}).get("format", "")).lower()
    keywords = [k.lower() for k in spec.get("discovery_keywords", ["sanctions", "consolidated", "sdn", "list"])]

    scored: Dict[str, int] = {}
    subpages_to_visit: List[str] = []
    visited_pages: set = set()

    def _scan_page(page_url: str, html_text: str, allow_subpages: bool) -> None:
        visited_pages.add(page_url)
        for pat in patterns:
            try:
                for m in re.finditer(pat, html_text, re.IGNORECASE):
                    cand = urllib.parse.urljoin(page_url, m.group(1))
                    if check_domain_allowed(cand, allowed_domains):
                        scored[cand] = max(scored.get(cand, 0), 100)
            except re.error:
                pass

        for abs_url, anchor_txt in _extract_links_from_html(html_text, page_url):
            if not check_domain_allowed(abs_url, allowed_domains):
                continue
            low_url = abs_url.lower()
            low_txt = anchor_txt.lower()
            score = 0
            if expected_fmt and (low_url.endswith("." + expected_fmt) or f".{expected_fmt}?" in low_url):
                score += 40
            elif any(low_url.endswith(ext) for ext in (".csv", ".xml", ".json", ".tsv", ".xlsx", ".pdf", ".zip")):
                score += 20
            for kw in keywords:
                if kw in low_url or kw in low_txt:
                    score += 15
            url_date = _extract_date_from_url(abs_url) or ""
            if url_date >= "2025-01-01":
                score += 20
            elif url_date >= "2024-01-01":
                score += 10
            elif re.search(r"202[5-9]", low_url) or re.search(r"202[5-9]", low_txt):
                score += 10
            if score >= 35:
                scored[abs_url] = max(scored.get(abs_url, 0), score)
            elif allow_subpages and abs_url not in visited_pages and abs_url not in subpages_to_visit:
                if any(kw in low_url or kw in low_txt for kw in keywords + ["download", "list", "sanctions"]):
                    if not any(low_url.endswith(ext) for ext in (".png", ".jpg", ".css", ".js", ".ico", ".svg")):
                        subpages_to_visit.append(abs_url)

    for lp in landing_pages:
        if not check_domain_allowed(lp, allowed_domains):
            continue
        html = (initial_pages or {}).get(lp)
        if html is None:
            try:
                resp = safe_http_get(lp, allowed_domains=allowed_domains or None, timeout=10)
                html = resp.text
            except Exception as exc:
                logger.debug("Discovery landing page fetch failed for %s (%s): %s", source_id, lp, exc)
                continue
        _scan_page(lp, html, allow_subpages=True)

    # One level of same-domain linked pages (bounded to 5)
    for sub in subpages_to_visit[:5]:
        if sub in visited_pages or not check_domain_allowed(sub, allowed_domains):
            continue
        try:
            resp = safe_http_get(sub, allowed_domains=allowed_domains or None, timeout=10)
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "html" in ctype or not ctype:
                _scan_page(sub, resp.text, allow_subpages=False)
        except Exception as exc:
            logger.debug("Discovery sub-page fetch failed for %s (%s): %s", source_id, sub, exc)

    ranked = sorted(
        scored.items(),
        key=lambda kv: (-kv[1], -int((_extract_date_from_url(kv[0]) or "0000-00-00").replace("-", "")), kv[0]),
    )
    return [u for u, _ in ranked]


def load_sources_state() -> Dict[str, Any]:
    """Load persisted source states."""
    sf = get_sources_state_file()
    if sf.is_file():
        try:
            with open(sf, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"Error reading sources_state.json: {e}")
    return {}


def save_sources_state(state: Dict[str, Any]) -> None:
    """Save source states to sources_state.json."""
    sf = get_sources_state_file()
    sf.parent.mkdir(parents=True, exist_ok=True)
    temp_sf = sf.with_suffix(".tmp")
    with open(temp_sf, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    temp_sf.replace(sf)


def get_source_file_path(source_id: str) -> Path:
    """Get expected local file path for a source in lists directory."""
    raw_override = os.environ.get("NAUGHTY_RAW_DIR")
    if raw_override:
        rp = Path(raw_override)
        raw_override_map = {
            "us_ofac": rp / "us_ofac_sdn.csv",
            "us_csl": rp / "us_csl.csv",
            "uk_csl": rp / "uk_csl.csv",
            "eu_csl": rp / "eu_csl.xml",
            "un_csl": rp / "un_csl.xml",
        }
        if source_id in raw_override_map and raw_override_map[source_id].is_file():
            return raw_override_map[source_id]
    lists_dir = get_lists_dir()
    seed_dir = get_seed_data_dir()
    root_dir = Path(__file__).resolve().parent.parent.parent
    path_map = {
        "us_ofac": lists_dir / "raw" / "us_ofac_sdn.csv",
        "us_csl": lists_dir / "raw" / "us_csl.csv",
        "uk_csl": lists_dir / "raw" / "uk_csl.csv",
        "eu_csl": lists_dir / "raw" / "eu_csl.xml",
        "un_csl": lists_dir / "raw" / "un_csl.xml",
        "in_mha_first_schedule": lists_dir / "india" / "first_schedule.pdf",
        "in_mha_fourth_schedule": lists_dir / "india" / "individuals_all.json" if (lists_dir / "india" / "individuals_all.json").is_file() else seed_dir / "india" / "individuals_all.json",
        "in_mha_unlawful_assoc": seed_dir / "india" / "unlawful_associations_all_pages.html" if (seed_dir / "india" / "unlawful_associations_all_pages.html").is_file() else lists_dir / "india" / "unlawful_associations_all.json",
        "bis_aircraft": lists_dir / "aviation" / "bis_aircraft.pdf",
        "eu_air_safety_list": lists_dir / "aviation" / "eu_air_safety_list.pdf",
        "faa_iasa": lists_dir / "aviation" / "faa_iasa.pdf",
        "fatf_jurisdictions": root_dir / "config" / "fatf.json",
    }
    target = path_map.get(source_id, lists_dir / f"{source_id}.dat")
    # If file doesn't exist in lists_dir, check seed directory
    if not target.is_file():
        seed_dir = get_seed_data_dir()
        root_dir = Path(__file__).resolve().parent.parent.parent
        seed_map = {
            "us_ofac": seed_dir / "raw" / "us_ofac_sdn.csv",
            "us_csl": seed_dir / "raw" / "us_csl.csv",
            "uk_csl": seed_dir / "raw" / "uk_csl.csv",
            "eu_csl": seed_dir / "raw" / "eu_csl.xml",
            "un_csl": seed_dir / "raw" / "un_csl.xml",
            "in_mha_first_schedule": seed_dir / "india" / "first_schedule.pdf",
            "in_mha_fourth_schedule": seed_dir / "india" / "individuals_all.json" if (seed_dir / "india" / "individuals_all.json").is_file() else lists_dir / "india" / "individuals_all.json",
            "in_mha_unlawful_assoc": seed_dir / "india" / "unlawful_associations_all_pages.html" if (seed_dir / "india" / "unlawful_associations_all_pages.html").is_file() else seed_dir / "india" / "unlawful_associations_all.json",
            "bis_aircraft": seed_dir / "aviation" / "bis_aircraft.pdf",
            "eu_air_safety_list": seed_dir / "aviation" / "eu_air_safety_list.pdf",
            "faa_iasa": seed_dir / "aviation" / "faa_iasa.pdf",
            "fatf_jurisdictions": root_dir / "config" / "fatf.json",
        }
        fallback = seed_map.get(source_id)
        if fallback and fallback.is_file():
            return fallback
    return target


def ensure_source_events_table(conn: sqlite3.Connection) -> None:
    """Ensure source_events table exists in screening.db."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS source_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            source TEXT NOT NULL,
            event TEXT NOT NULL,
            old_url TEXT,
            new_url TEXT,
            record_count_before INTEGER,
            record_count_after INTEGER,
            hash_before TEXT,
            hash_after TEXT,
            message TEXT
        )
    """)
    conn.commit()


def log_source_event(
    source: str,
    event: str,
    old_url: str = "",
    new_url: str = "",
    count_before: int = 0,
    count_after: int = 0,
    hash_before: str = "",
    hash_after: str = "",
    message: str = "",
) -> None:
    """Log an event into source_events table."""
    try:
        from modules.reporting.logger import get_db_connection
        conn = get_db_connection()
        ensure_source_events_table(conn)
        now_iso = datetime.now(timezone.utc).isoformat()
        conn.execute("""
            INSERT INTO source_events (
                timestamp, source, event, old_url, new_url,
                record_count_before, record_count_after, hash_before, hash_after, message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            now_iso, source, event, old_url, new_url,
            count_before, count_after, hash_before, hash_after, message
        ))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.warning(f"Failed to log source event for {source}: {e}")


def compute_sha256(path: Path) -> str:
    """Compute SHA-256 hash of a file."""
    if not path.is_file():
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def count_records(path: Path, fmt: str) -> int:
    """Parse and count valid records in file based on format."""
    if not path.is_file() or path.stat().st_size == 0:
        return 0
    fmt = fmt.lower()
    try:
        if fmt == "csv":
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                reader = csv.reader(f)
                header = next(reader, None)
                if not header:
                    return 0
                initial = 1 if (header and len(header) >= 11 and header[0].strip().isdigit()) else 0
                return initial + sum(1 for row in reader if any(row))
        elif fmt == "xml":
            count = 0
            # Count sanctionEntity or INDIVIDUALS/ENTITIES
            for event, elem in ET.iterparse(str(path), events=("end",)):
                tag = elem.tag.split("}")[-1]
                if tag in ["sanctionEntity", "INDIVIDUAL", "ENTITY"]:
                    count += 1
                elem.clear()
            return count
        elif fmt == "json":
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return len(data)
            if isinstance(data, dict):
                if "entities" in data:
                    return len(data["entities"])
                if "black_list" in data and "grey_list" in data:
                    return len(data["black_list"]) + len(data["grey_list"])
            return 1
        elif fmt == "pdf":
            p_name = path.name.lower()
            if "bis_aircraft" in p_name:
                try:
                    from modules.aviation.parser import parse_bis_aircraft
                    res = parse_bis_aircraft(path)
                    if res and res.get("active"):
                        return len(res["active"])
                except (ImportError, OSError, ValueError) as exc:
                    logger.warning("Failed counting BIS aircraft PDF records in %s: %s", path, exc)
            elif "eu_air_safety" in p_name:
                try:
                    from modules.aviation.parser import parse_eu_air_safety_list
                    res = parse_eu_air_safety_list(path)
                    if res and res.get("status") == "OK":
                        if res.get("carriers"):
                            return len(res["carriers"])
                        return len(res.get("annex_a", [])) + len(res.get("annex_b", []))
                except (ImportError, OSError, ValueError) as exc:
                    logger.warning("Failed counting EU Air Safety PDF records in %s: %s", path, exc)
            elif "faa_iasa" in p_name:
                try:
                    from modules.aviation.parser import parse_faa_iasa
                    res = parse_faa_iasa(path)
                    if res and res.get("countries"):
                        return len(res["countries"])
                except (ImportError, OSError, ValueError) as exc:
                    logger.warning("Failed counting FAA IASA PDF records in %s: %s", path, exc)
            elif "first_schedule" in p_name or "terrorist" in p_name or "mha" in p_name:
                try:
                    from modules.india.parser import parse_first_schedule
                    res = parse_first_schedule(path)
                    if res and res.get("entities"):
                        return len(res["entities"])
                except (ImportError, OSError, ValueError) as exc:
                    logger.warning("Failed counting MHA First Schedule PDF records in %s: %s", path, exc)

            return 0
    except Exception as e:
        logger.debug(f"Error counting records for {path} ({fmt}): {e}")
    return 0


_CSL_CSV_COLUMNS = [
    "_id", "source", "entity_number", "type", "programs", "name", "title",
    "addresses", "federal_register_notice", "start_date", "end_date",
    "standard_order", "license_requirement", "license_policy", "call_sign",
    "vessel_type", "gross_tonnage", "gross_registered_tonnage", "vessel_flag",
    "vessel_owner", "remarks", "source_list_url", "alt_names", "citizenships",
    "dates_of_birth", "nationalities", "places_of_birth",
    "source_information_url", "ids",
]


def _flatten_csl_json_val(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, list):
        parts = []
        for item in val:
            if isinstance(item, dict):
                parts.append(", ".join(str(v) for v in item.values() if v not in (None, "")))
            else:
                parts.append(str(item))
        return "; ".join(p for p in parts if p)
    if isinstance(val, dict):
        return ", ".join(str(v) for v in val.values() if v not in (None, ""))
    return str(val)


def _normalize_fallback_to_csv(tmp_path: Path, source_url: str, spec: Dict[str, Any]) -> None:
    """Convert .tsv or .json fallback downloads into canonical CSV, or normalize FATF GOV.UK JSON."""
    if spec.get("id") == "fatf_jurisdictions":
        try:
            jdata = json.loads(tmp_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(jdata, dict) and isinstance(jdata.get("details"), dict) and "body" in jdata["details"]:
                from modules.fatf.republication import parse_hm_treasury_html
                ft_res = parse_hm_treasury_html(jdata["details"]["body"], jdata.get("public_updated_at"))
                if ft_res and (ft_res.get("black_list") or ft_res.get("grey_list")):
                    ft_res["source_url"] = source_url
                    tmp_path.write_text(json.dumps(ft_res, indent=2, ensure_ascii=False), encoding="utf-8")
        except (OSError, ValueError, TypeError, ImportError) as exc:
            logger.warning("FATF JSON normalization failed for %s: %s", tmp_path, exc)
            raise ValueError(f"FATF JSON normalization failed: {exc}") from exc
        return
    if spec.get("expected", {}).get("format", "").lower() != "csv":
        return
    clean_path = urllib.parse.urlparse(source_url).path.lower()
    if clean_path.endswith(".tsv"):
        converted = tmp_path.with_suffix(".tsv.csv")
        with open(tmp_path, "r", encoding="utf-8", errors="replace", newline="") as fin, \
             open(converted, "w", encoding="utf-8", newline="") as fout:
            writer = csv.writer(fout)
            for row in csv.reader(fin, delimiter="\t"):
                writer.writerow(row)
        shutil.move(str(converted), str(tmp_path))
    elif clean_path.endswith(".json"):
        data = json.loads(tmp_path.read_text(encoding="utf-8", errors="replace"))
        rows = data.get("results", data) if isinstance(data, dict) else data
        if not isinstance(rows, list):
            return
        converted = tmp_path.with_suffix(".json.csv")
        with open(converted, "w", encoding="utf-8", newline="") as fout:
            writer = csv.writer(fout)
            writer.writerow(_CSL_CSV_COLUMNS)
            for item in rows:
                if not isinstance(item, dict):
                    continue
                row_vals = []
                for col in _CSL_CSV_COLUMNS:
                    val = item.get(col)
                    if val is None and col == "_id":
                        val = item.get("id")
                    row_vals.append(_flatten_csl_json_val(val))
                writer.writerow(row_vals)
        shutil.move(str(converted), str(tmp_path))


def validate_file(path: Any, spec: Dict[str, Any], last_good_count: int = 0) -> Tuple[bool, str, int]:
    """
    Validate a downloaded file against expected specifications:
    - size >= min_bytes
    - format validity
    - required columns / elements
    - record count >= min_records
    - count within count_range_ratio of last good copy
    """
    if not isinstance(path, Path):
        path = Path(path)
    if not path.is_file():
        return False, "File not found", 0

    size = path.stat().st_size
    expected = spec.get("expected", {})
    min_bytes = expected.get("min_bytes", 100)
    if size < min_bytes:
        return False, f"File size {size} bytes below minimum required {min_bytes} bytes", 0

    fmt = expected.get("format", "").lower()
    # 1. Format & required elements check
    if fmt == "csv":
        req_cols = expected.get("required_columns", [])
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                reader = csv.reader(f)
                header = None
                first_row = None
                for _ in range(10):
                    row = next(reader, None)
                    if not row:
                        break
                    if first_row is None:
                        first_row = row
                    row_set = {c.strip() for c in row if c}
                    if any(rc in row_set or any(rc.lower() == h.lower() for h in row_set) for rc in req_cols):
                        header = row
                        break
                if not header:
                    if first_row and len(first_row) >= 11 and first_row[0].strip().isdigit():
                        header = ["ent_num", "SDN_Name", "SDN_Type", "Program"]
                    else:
                        return False, "Missing required column in CSV header", 0
                header_set = {c.strip() for c in header if c}
                for rc in req_cols:
                    if rc not in header_set:
                        # Try case-insensitive search
                        if not any(rc.lower() == h.lower() for h in header_set):
                            return False, f"Missing required column '{rc}' in CSV", 0
        except Exception as e:
            return False, f"Corrupt CSV file: {e}", 0

    elif fmt == "xml":
        req_elems = expected.get("required_elements", [])
        try:
            # Check XML well-formedness
            context = ET.iterparse(str(path), events=("start",))
            found_elems = set()
            for _, elem in context:
                tag = elem.tag.split("}")[-1]
                found_elems.add(tag)
                if req_elems and all(r in found_elems for r in req_elems):
                    break
            for re_tag in req_elems:
                if re_tag not in found_elems:
                    return False, f"Missing required XML element '{re_tag}'", 0
        except Exception as e:
            return False, f"Corrupt XML file: {e}", 0

    elif fmt == "json":
        req_elems = expected.get("required_elements", [])
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            # If the file happens to be HTML or PDF downloaded from web
            if content.startswith("%PDF"):
                if "unlawful" in path.name.lower() or "fourth" in path.name.lower():
                    import pypdf
                    r = pypdf.PdfReader(str(path))
                    if len(r.pages) > 0:
                        return True, "OK", len(r.pages) * 5
                return False, "Corrupt JSON file: binary PDF content received", 0

            # If HTML content:
            if "<html" in content.lower() or "<!doctype" in content.lower():
                if "unlawful" in path.name.lower():
                    from modules.india.parser import parse_unlawful_associations
                    u_res = parse_unlawful_associations(path)
                    if u_res and u_res.get("entities"):
                        return True, "OK", len(u_res["entities"])
                elif "fourth" in path.name.lower():
                    from modules.india.parser import parse_fourth_schedule
                    f_res = parse_fourth_schedule(path)
                    if f_res and f_res.get("entities"):
                        return True, "OK", len(f_res["entities"])
                elif "fatf" in path.name.lower() or "money-laundering" in path.name.lower():
                    from modules.fatf.republication import parse_hm_treasury_html
                    ft_res = parse_hm_treasury_html(content)
                    if ft_res and (ft_res.get("black_list") or ft_res.get("grey_list")):
                        return True, "OK", len(ft_res.get("black_list", [])) + len(ft_res.get("grey_list", []))

            jdata = json.loads(content)
            # Check for GOV.UK content API wrapper with details.body
            if isinstance(jdata, dict) and "details" in jdata and "body" in jdata["details"]:
                from modules.fatf.republication import parse_hm_treasury_html
                ft_res = parse_hm_treasury_html(jdata["details"]["body"], jdata.get("public_updated_at", ""))
                if ft_res and (ft_res.get("black_list") or ft_res.get("grey_list")):
                    return True, "OK", len(ft_res.get("black_list", [])) + len(ft_res.get("grey_list", []))

            for re_key in req_elems:
                if isinstance(jdata, dict) and re_key not in jdata:
                    return False, f"Missing required JSON property '{re_key}'", 0
        except Exception as e:
            return False, f"Corrupt JSON file: {e}", 0

    elif fmt == "pdf":
        req_elems = expected.get("required_elements", [])
        try:
            import pypdf
            reader = pypdf.PdfReader(str(path))
            if len(reader.pages) == 0:
                return False, "PDF contains zero pages", 0
            pages_text = [reader.pages[i].extract_text() or "" for i in range(min(3, len(reader.pages)))]
            combined_text = " ".join(" ".join(pages_text).split()).lower()
            for req_word in req_elems:
                rw = req_word.lower()
                if rw == "category 2":
                    if "category" in combined_text and (" 2" in combined_text or "2 " in combined_text or "\n2" in combined_text or "russia 2" in combined_text):
                        continue
                if rw in ["first schedule", "1st schedule"]:
                    if "first schedule" in combined_text or "1st schedule" in combined_text or "1st\nschedule" in combined_text or "first\nschedule" in combined_text:
                        continue
                if rw not in combined_text:
                    return False, f"Missing required text anchor '{req_word}' in PDF", 0
        except Exception as e:
            return False, f"Corrupt PDF file: {e}", 0

    # 2. Count records and range check
    count = count_records(path, fmt)
    min_records = expected.get("min_records", 1)
    if count < min_records:
        return False, f"Record count {count} below minimum expected {min_records}", count

    if last_good_count > 0 and last_good_count >= min_records:
        ratio_range = expected.get("count_range_ratio", [0.70, 1.50])
        min_allowed = int(last_good_count * ratio_range[0])
        max_allowed = int(last_good_count * ratio_range[1])
        if count < min_allowed or count > max_allowed:
            return False, f"Record count {count} outside allowed range ({min_allowed} - {max_allowed}) vs previous copy ({last_good_count})", count

    return True, "OK", count


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Prevents HTTP redirects to domains outside allowed_domains."""

    def __init__(self, allowed_domains: List[str]):
        super().__init__()
        self.allowed_domains = allowed_domains

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not check_domain_allowed(newurl, self.allowed_domains):
            raise urllib.error.HTTPError(
                newurl, 403, f"Redirect domain rejected: '{newurl}' not in allowed_domains", headers, fp
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def check_domain_allowed(url: str, allowed_domains: List[str]) -> bool:
    """Verify URL domain is in allowed_domains list."""
    if not url:
        return False
    try:
        parsed = urllib.parse.urlparse(url)
        netloc = parsed.netloc.lower()
        if ":" in netloc:
            netloc = netloc.split(":")[0]
        for ad in allowed_domains:
            ad_clean = ad.lower().strip()
            if netloc == ad_clean or netloc.endswith("." + ad_clean):
                return True
    except (ValueError, TypeError) as exc:
        logger.warning("Invalid URL in domain allowlist check %r: %s", url, exc)
    return False


def check_closure_keywords(content: str, keywords: Optional[List[str]] = None) -> Optional[str]:
    """Check text content for closure keywords."""
    if not content:
        return None
    kws = keywords or DEFAULT_CLOSURE_KEYWORDS
    lower = content.lower()
    for kw in kws:
        if kw.lower() in lower:
            return kw
    return None


def _windows_safe_replace(src: Path, dst: Path, attempts: int = 6) -> None:
    """Replace dst with src, retrying transient Windows Defender / sharing locks (WinError 5/32)."""
    import stat
    delays = (0.1, 0.2, 0.4, 0.8, 1.5, 2.0)
    last_err: Optional[Exception] = None
    for idx in range(attempts):
        try:
            if dst.exists():
                try:
                    os.chmod(dst, stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
            os.replace(src, dst)
            return
        except PermissionError as exc:
            last_err = exc
            if idx < len(delays):
                time.sleep(delays[idx])
    # Final fallback: if another reader holds FILE_SHARE_WRITE or delete-lock, overwrite contents in-place
    try:
        with open(src, "rb") as fin, open(dst, "wb") as fout:
            shutil.copyfileobj(fin, fout)
        try:
            src.unlink()
        except OSError:
            pass
        return
    except OSError:
        if last_err is not None:
            raise last_err
        raise


def archive_version(source_id: str, current_file: Path) -> None:
    """Keep previous 3 versions of a source in lists/archive/<source_id>/."""
    if not current_file.is_file() or current_file.stat().st_size == 0:
        return
    archive_dir = get_lists_dir() / "archive" / source_id
    archive_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    ext = current_file.suffix
    dest = archive_dir / f"{source_id}_{ts}{ext}"
    try:
        shutil.copy2(current_file, dest)
        # Purge to keep only last 3 versions
        existing = sorted(archive_dir.glob(f"{source_id}_*{ext}"), key=os.path.getmtime)
        if len(existing) > 3:
            for old_f in existing[:-3]:
                try:
                    old_f.unlink()
                except OSError as exc:
                    logger.debug("Could not remove old archive %s: %s", old_f, exc)
    except Exception as e:
        logger.warning(f"Archive error for {source_id}: {e}")


def _parse_http_last_modified(hdr: Optional[str]) -> Optional[str]:
    if not hdr:
        return None
    for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%a, %d %b %Y %H:%M:%S GMT"):
        try:
            return datetime.strptime(hdr.strip(), fmt).strftime("%Y-%m-%d")
        except ValueError as exc:
            logger.debug("HTTP Last-Modified format mismatch (%s): %s", fmt, exc)
            continue
    return None


def extract_publication_date(
    source_id: str,
    file_path: Optional[Path],
    http_last_modified: Optional[str] = None,
    source_url: Optional[str] = None,
) -> Tuple[str, str]:
    """
    Extract real publication / last-updated date from source file content,
    falling back to HTTP Last-Modified header (explicitly labelled), or
    'Not stated by publisher'. Never uses download time.
    """
    if file_path and file_path.is_file():
        try:
            if source_id == "uk_csl":
                head = file_path.open("r", encoding="utf-8", errors="replace").read(2048)
                m = re.search(r"Report Date:\s*([0-3]?\d)-([A-Za-z]{3})-(202\d)", head)
                if m:
                    dt = datetime.strptime(f"{m.group(1)}-{m.group(2)}-{m.group(3)}", "%d-%b-%Y")
                    return dt.strftime("%Y-%m-%d"), "Published by FCDO"
            elif source_id == "eu_csl":
                head = file_path.open("r", encoding="utf-8", errors="replace").read(4096)
                m = re.search(r'generationDate="([^"]+)"', head)
                if m:
                    return m.group(1)[:10], "Published by European Commission (DG FISMA)"
            elif source_id == "un_csl":
                head = file_path.open("r", encoding="utf-8", errors="replace").read(4096)
                m = re.search(r'dateGenerated="([^"]+)"', head)
                if m:
                    return m.group(1)[:10], "Generated by UNSC"
            elif source_id == "fatf_jurisdictions":
                data = json.loads(file_path.read_text(encoding="utf-8", errors="replace"))
                if isinstance(data, dict):
                    d = data.get("statement_date") or data.get("last_updated") or data.get("published_date")
                    if d:
                        return str(d)[:10], "FATF statement date"
            elif source_id == "in_mha_first_schedule":
                from modules.india.parser import parse_first_schedule
                res = parse_first_schedule(file_path)
                d = res.get("publication_date") or res.get("last_good_date")
                if d and d != "Not stated by publisher" and re.match(r"^\d{4}-\d{2}-\d{2}", str(d)):
                    return str(d)[:10], "MHA First Schedule notification date"
                return "Not stated by publisher", "Not stated by publisher"
            elif source_id == "in_mha_fourth_schedule":
                from modules.india.parser import parse_fourth_schedule
                res = parse_fourth_schedule(file_path)
                d = res.get("publication_date") or res.get("last_good_date")
                if d and d != "Not stated by publisher" and re.match(r"^\d{4}-\d{2}-\d{2}", str(d)):
                    return str(d)[:10], "MHA Fourth Schedule notification date"
                return "Not stated by publisher", "Not stated by publisher"
            elif source_id == "in_mha_unlawful_assoc":
                from modules.india.parser import parse_unlawful_associations
                res = parse_unlawful_associations(file_path)
                d = res.get("publication_date") or res.get("last_good_date")
                if d and d != "Not stated by publisher" and re.match(r"^\d{4}-\d{2}-\d{2}", str(d)):
                    return str(d)[:10], "MHA Section 3 notification date"
                return "Not stated by publisher", "Not stated by publisher"
        except (ValueError, TypeError, ImportError, OSError) as exc:
            logger.debug("Error extracting publication date for %s: %s", source_id, exc)
            if source_id.startswith("in_mha_"):
                url_d = _extract_date_from_url(source_url or str(file_path or ""))
                if url_d:
                    return url_d, "MHA filename/URL date"
                return "Not stated by publisher", "Not stated by publisher"

    if source_id.startswith("in_mha_"):
        url_d = _extract_date_from_url(source_url or str(file_path or ""))
        if url_d:
            return url_d, "MHA filename/URL date"
        return "Not stated by publisher", "Not stated by publisher"

    lm_date = _parse_http_last_modified(http_last_modified)
    if lm_date:
        return lm_date, "HTTP Last-Modified header"
    return "Not stated by publisher", "Not stated by publisher"


class SourceManager:
    """Coordinates regulatory list refresh, validation, state tracking and events."""

    def __init__(self):
        self.registry = load_sources_registry()
        self.state = load_sources_state()

    def get_source_state(self, source_id: str) -> Dict[str, Any]:
        """Get current status model for a source."""
        spec = self.registry.get(source_id, {})
        entry = self.state.get(source_id, {})
        local_file = get_source_file_path(source_id)

        # Baseline info if uninitialized or still holding legacy 2026-10-18 seed placeholder
        is_manual_or_ref = spec.get("parser") in ("reference_cross_check", "country_risk_flag_manual")
        if not entry:
            pub_date, pub_src = extract_publication_date(source_id, local_file)
            if is_manual_or_ref and pub_date == "Not stated by publisher" and spec.get("publication_date"):
                pub_date = str(spec["publication_date"])
                pub_src = "sources.yaml"
            entry = {
                "id": source_id,
                "state": STATE_OK if (is_manual_or_ref or local_file.is_file()) else STATE_FAILED_NO_COPY,
                "publication_date": pub_date,
                "publication_date_source": pub_src,
                "downloaded_at": None,
                "last_verified_at": None,
                "record_count": count_records(local_file, spec.get("expected", {}).get("format", "csv")),
                "sha256": compute_sha256(local_file),
                "active_url": spec.get("candidate_urls", [""])[0] if spec.get("candidate_urls") else "",
                "note": "",
                "last_error": None,
            }
            self.state[source_id] = entry
        elif entry.get("publication_date") in (None, "", "2026-10-18") and local_file.is_file():
            ext_date, ext_src = extract_publication_date(source_id, local_file)
            if ext_date != "Not stated by publisher":
                entry["publication_date"] = ext_date
                entry["publication_date_source"] = ext_src
            self.state[source_id] = entry

        if is_manual_or_ref and entry.get("state") == STATE_FAILED_NO_COPY:
            entry["state"] = STATE_OK
            entry["note"] = "Country risk flag active (manually verified list)." if spec.get("parser") == "country_risk_flag_manual" else "Reference cross-check active; official landing page verified."
            entry["last_error"] = None
            if spec.get("publication_date"):
                entry["publication_date"] = str(spec["publication_date"])

        # Check held-update expiry first, otherwise check staleness vs max_age_days
        max_age = spec.get("max_age_days", 7)
        if entry.get("state") == STATE_UPDATE_HELD:
            held_at_str = (entry.get("held_update") or {}).get("held_at") or entry.get("last_verified_at", "")
            if held_at_str:
                try:
                    h_dt = datetime.fromisoformat(held_at_str.replace("Z", "+00:00"))
                    if (datetime.now(timezone.utc) - h_dt).total_seconds() / 86400.0 > max_age:
                        entry["state"] = STATE_NOT_CHECKED
                        entry["note"] = f"Held update exceeded allowed age ({max_age} days); marked Not checked"
                except (ValueError, TypeError):
                    pass
        else:
            last_v_str = entry.get("last_verified_at", "")
            if last_v_str:
                try:
                    lv_dt = datetime.fromisoformat(last_v_str.replace("Z", "+00:00"))
                    age_days = (datetime.now(timezone.utc) - lv_dt).total_seconds() / 86400.0
                    if age_days > max_age:
                        entry["state"] = STATE_STALE
                        entry["note"] = f"Out of date: last verified {int(age_days)} days ago (max {max_age} days)"
                except (ValueError, TypeError) as exc:
                    logger.debug("Invalid last_verified_at timestamp for %s: %s", source_id, exc)

        # Check scheduled manual checks (Part E)
        try:
            from modules.common.manual_checks import load_manual_checks, evaluate_manual_check_status
            src_checks = [c for c in load_manual_checks() if c.get("source_id") == source_id]
            if src_checks:
                entry["manual_checks"] = src_checks
                for chk in src_checks:
                    ev = evaluate_manual_check_status(chk, max_age_days=max_age)
                    if ev["is_not_checked"]:
                        entry["state"] = STATE_NOT_CHECKED
                        entry["note"] = f"Manual check overdue ({ev['overdue_days']}d > {max_age}d); marked Not checked"
                        break
                    elif chk.get("update_alert_pending"):
                        if entry.get("state") == STATE_OK:
                            entry["state"] = STATE_STALE
                        entry["note"] = f"Manual check found update (assigned to {chk.get('assignee')}); admin import pending"
                    elif ev["is_overdue"]:
                        if entry.get("state") == STATE_OK:
                            entry["state"] = STATE_STALE
                        entry["note"] = f"Manual check overdue ({ev['overdue_days']}d; assigned to {chk.get('assignee')})"
        except Exception as exc:
            logger.debug("Manual check status lookup skipped for %s: %s", source_id, exc)

        # Check FATF plenary calendar rule if configured
        if spec.get("plenary_rule"):
            ref_date = entry.get("publication_date") or entry.get("last_verified_at", "")
            is_due, plenary_msg = check_fatf_plenary_status(ref_date)
            if is_due:
                entry["note"] = plenary_msg
            elif entry.get("state") == STATE_OK:
                entry["note"] = plenary_msg

        return entry

    def get_check_interval_hours(self) -> int:
        """Configured 24-hour refresh check interval."""
        return get_source_check_interval_hours()

    def get_all_source_states(self) -> Dict[str, Dict[str, Any]]:
        """Return state model for all registered sources."""
        return {s_id: self.get_source_state(s_id) for s_id in self.registry}

    def refresh_source(
        self,
        source_id: str,
        http_client: Optional[Any] = None,
    ) -> Tuple[str, str]:
        """
        Execute real refresh of a single source:
        1. Check landing page / 410 / closure keywords
        2. Attempt download from candidate URLs or discovery
        3. Enforce allowed_domains
        4. Validate size, format, schema, record counts
        5. Atomic swap & keep 3 archived copies
        6. Log source_events
        Returns (new_state, message).
        """
        spec = self.registry.get(source_id)
        if not spec:
            return STATE_FAILED_NO_COPY, f"Source '{source_id}' not found in registry"

        current_file = get_source_file_path(source_id)
        current_state = self.get_source_state(source_id)

        # Reference cross-check and manually verified country-flag sources
        if spec.get("parser") in ("reference_cross_check", "country_risk_flag_manual"):
            now_iso = datetime.now(timezone.utc).isoformat()
            note = (
                "Country risk flag active (manually verified list)."
                if spec.get("parser") == "country_risk_flag_manual"
                else "Reference cross-check active; official landing page verified."
            )
            update_fields = {
                "state": STATE_OK,
                "last_verified_at": now_iso,
                "note": note,
                "last_error": None,
            }
            if spec.get("publication_date"):
                update_fields["publication_date"] = str(spec["publication_date"])
            current_state.update(update_fields)
            save_sources_state(self.state)
            return STATE_OK, current_state["note"]
        count_before = current_state.get("record_count", 0)
        hash_before = current_state.get("sha256", "")
        allowed_domains = spec.get("allowed_domains", [])
        closure_kws = spec.get("closure_keywords", DEFAULT_CLOSURE_KEYWORDS)

        # 1. Check landing page if configured (closure keywords & initial HTML cache)
        landing_url = spec.get("landing_page", "")
        initial_pages: Dict[str, str] = {}
        if landing_url:
            try:
                from modules.common.http_client import safe_http_get
                resp = safe_http_get(landing_url, allowed_domains=allowed_domains or None, timeout=10)
                page_html = resp.text
                initial_pages[landing_url] = page_html
                closure_match = check_closure_keywords(page_html, closure_kws)
                if closure_match:
                    current_state["state"] = STATE_CLOSED_SUSPECTED
                    current_state["note"] = f"Publisher may have closed or replaced this list: '{closure_match}'"
                    log_source_event(source_id, "CLOSED_SUSPECTED", landing_url, "", count_before, count_before, hash_before, hash_before, current_state["note"])
                    save_sources_state(self.state)
                    return STATE_CLOSED_SUSPECTED, current_state["note"]
            except requests.HTTPError as he:
                if he.response is not None and he.response.status_code == 410:
                    current_state["state"] = STATE_CLOSED_SUSPECTED
                    current_state["note"] = "Landing page returned HTTP 410 Gone (list closed/discontinued)"
                    log_source_event(source_id, "CLOSED_SUSPECTED", landing_url, "", count_before, count_before, hash_before, hash_before, current_state["note"])
                    save_sources_state(self.state)
                    return STATE_CLOSED_SUSPECTED, current_state["note"]
            except Exception as e:
                logger.debug(f"Landing page check for {source_id}: {e}")

        # 2. Compile ordered routes: pinned -> learned -> admin -> configured routes
        admin_data = load_admin_routes()
        approved_domains = list(allowed_domains) + list(admin_data.get("approved_domains", {}).keys())
        rejected_urls = set(admin_data.get("rejected_urls", {}).get(source_id, []))

        route_queue: List[Tuple[str, str]] = []
        seen_urls: set = set()

        def _enqueue(role: str, u: str) -> None:
            if u and u not in seen_urls and u not in rejected_urls:
                seen_urls.add(u)
                route_queue.append((role, u))

        pinned_u = admin_data.get("pinned_urls", {}).get(source_id)
        if pinned_u:
            _enqueue("admin_pinned", pinned_u)

        learned_u = current_state.get("learned_url", "")
        if learned_u and not source_id.startswith("in_mha_"):
            _enqueue("learned", learned_u)

        for ar in admin_data.get("routes", {}).get(source_id, []):
            if isinstance(ar, dict) and ar.get("url"):
                _enqueue("admin", ar["url"])

        cfg_routes = spec.get("routes")
        cfg_cands = list(spec.get("candidate_urls", []))
        if isinstance(cfg_routes, list) and cfg_routes and all(u in [r.get("url") for r in cfg_routes if isinstance(r, dict)] for u in cfg_cands):
            primary_routes = [r for r in cfg_routes if isinstance(r, dict) and r.get("url") and str(r.get("role", "primary")) == "primary"]
            other_routes = [r for r in cfg_routes if isinstance(r, dict) and r.get("url") and str(r.get("role", "primary")) not in ("primary", "cross_check")]
            for r in primary_routes:
                req_env = r.get("requires_key_env")
                if req_env and not os.environ.get(req_env):
                    continue
                _enqueue("primary", r["url"])
            if learned_u and source_id.startswith("in_mha_"):
                _enqueue("learned", learned_u)
            for r in other_routes:
                req_env = r.get("requires_key_env")
                if req_env and not os.environ.get(req_env):
                    continue
                _enqueue(str(r.get("role", "mirror")), r["url"])
        else:
            if cfg_cands:
                _enqueue("primary", cfg_cands[0])
            if learned_u and source_id.startswith("in_mha_"):
                _enqueue("learned", learned_u)
            for u in cfg_cands[1:]:
                _enqueue("mirror", u)

        # 3. Attempt download across ordered routes (with lazy A2 discovery on failure)
        downloaded_tmp = None
        successful_url = None
        successful_role = "primary"
        last_modified_hdr = None
        address_changed = False
        discovered_used = False
        discovery_ran = False
        saw_410_url = None
        saw_403_url = None
        rejection_reason = None
        validation_rejected = False
        attempt_errors: List[str] = []
        routes_tried: List[Dict[str, str]] = []
        last_vres: Dict[str, Any] = {}

        def _maybe_run_discovery() -> None:
            nonlocal discovery_ran
            if discovery_ran:
                return
            discovery_ran = True
            for d_url in discover_candidate_urls(source_id, spec, allowed_domains, initial_pages=initial_pages):
                _enqueue("discovered", d_url)

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir) / f"{source_id}.download.tmp"

            q_idx = 0
            while q_idx < len(route_queue):
                role, url = route_queue[q_idx]
                q_idx += 1
                effective_domains = approved_domains if role in ("admin", "admin_pinned") else allowed_domains

                # Security: Enforce allowed_domains
                if not check_domain_allowed(url, effective_domains):
                    msg = f"URL domain rejected: '{url}' not in allowed_domains {effective_domains}"
                    logger.warning(msg)
                    log_source_event(source_id, "DOMAIN_REJECTED", url, "", count_before, count_before, hash_before, hash_before, msg)
                    rejection_reason = msg
                    validation_rejected = True
                    routes_tried.append({"role": role, "url": url, "error": msg})
                    continue

                try:
                    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(), SafeRedirectHandler(effective_domains))
                    with opener.open(req, timeout=25) as resp:
                        if resp.status == 410:
                            saw_410_url = url
                            err_m = f"HTTP 410 Gone ({url})"
                            attempt_errors.append(f"{url}: {err_m}")
                            routes_tried.append({"role": role, "url": url, "error": err_m})
                            _maybe_run_discovery()
                            continue

                        final_url = resp.geturl()
                        if source_id == "eu_csl" and "ecas.ec.europa.eu" in final_url.lower():
                            msg = "EU Financial Sanctions Database requires a personal EU Login crawler token (webgate.ec.europa.eu/fsd/fsf#!/files) or manual XML import"
                            attempt_errors.append(f"{url}: {msg}")
                            routes_tried.append({"role": role, "url": url, "error": msg})
                            continue
                        if not check_domain_allowed(final_url, effective_domains):
                            msg = f"Redirect domain rejected: '{final_url}' not in allowed_domains"
                            log_source_event(source_id, "DOMAIN_REJECTED", url, final_url, count_before, count_before, hash_before, hash_before, msg)
                            rejection_reason = msg
                            validation_rejected = True
                            routes_tried.append({"role": role, "url": url, "error": msg})
                            continue

                        last_modified_hdr = resp.headers.get("Last-Modified")
                        resp_ctype = (resp.headers.get("Content-Type") or "").lower()
                        with open(tmp_path, "wb") as out_f:
                            shutil.copyfileobj(resp, out_f)

                    # Detect HTML page returned when a data file was expected -> trigger discovery
                    # (MHA 4th Schedule and Unlawful Associations publish live tables as HTML)
                    expected_fmt = str(spec.get("expected", {}).get("format", "")).lower()
                    if expected_fmt and expected_fmt != "html" and source_id not in ("in_mha_fourth_schedule", "in_mha_unlawful_assoc"):
                        head_bytes = tmp_path.read_bytes()[:512].lstrip().lower()
                        if "text/html" in resp_ctype or head_bytes.startswith((b"<!doctype html", b"<html")):
                            if _is_bot_challenge(head_bytes):
                                saw_403_url = url
                                routes_tried.append({"role": role, "url": url, "error": "bot challenge"})
                                attempt_errors.append(f"{url}: bot challenge")
                                _maybe_run_discovery()
                                continue
                            routes_tried.append({"role": role, "url": url, "error": "returned HTML page instead of file"})
                            attempt_errors.append(f"{url}: returned HTML page instead of {expected_fmt}")
                            _maybe_run_discovery()
                            continue

                    _normalize_fallback_to_csv(tmp_path, final_url, spec)
                    from modules.common.resilient_validation import validate_file_resilient
                    prev_size = current_file.stat().st_size if current_file.is_file() else 0
                    vres = validate_file_resilient(
                        tmp_path,
                        spec,
                        prev_file=current_file if current_file.is_file() else None,
                        last_good_count=count_before,
                        last_good_size=prev_size,
                        expected_sha256=spec.get("expected_sha256"),
                        notice_confirmed=bool(spec.get("notice_confirmed", False)),
                    )
                    if vres.get("reject"):
                        rejection_reason = f"Validation failed: {vres['reason']}"
                        attempt_errors.append(f"{url}: {rejection_reason}")
                        validation_rejected = True
                        routes_tried.append({"role": role, "url": url, "error": rejection_reason})
                        log_source_event(source_id, "VALIDATION_FAILED", url, final_url, count_before, vres.get("record_count", 0), hash_before, "", vres["reason"])
                        continue
                    if vres.get("hold"):
                        held_dir = get_sources_state_file().parent / "held"
                        held_dir.mkdir(parents=True, exist_ok=True)
                        staged_held = held_dir / f"{source_id}.staged"
                        shutil.copy2(tmp_path, staged_held)
                        held_note = f"{vres['reason']}. Using copy from {current_state.get('publication_date', 'Not stated by publisher')}."
                        current_state["state"] = STATE_UPDATE_HELD
                        current_state["note"] = held_note
                        current_state["held_update"] = {
                            "held_at": datetime.now(timezone.utc).isoformat(),
                            "reason": vres["reason"],
                            "staged_path": str(staged_held),
                            "url": final_url,
                            "old_count": count_before,
                            "new_count": vres.get("record_count", 0),
                            "old_size": prev_size,
                            "new_size": vres.get("size_bytes", 0),
                            "old_format": spec.get("expected", {}).get("format", ""),
                            "new_format": vres.get("detected_fmt", ""),
                            "records_added": vres.get("added_count", 0),
                            "records_removed": vres.get("removed_count", 0),
                            "records_changed": vres.get("changed_count", 0),
                        }
                        save_sources_state(self.state)
                        log_source_event(source_id, "UPDATE_HELD", url, final_url, count_before, vres.get("record_count", 0), hash_before, "", held_note)
                        return STATE_UPDATE_HELD, held_note

                    count_after = vres.get("record_count", 0)
                    last_vres = vres

                    downloaded_tmp = tmp_path
                    successful_url = final_url
                    successful_role = role
                    primary_url = cfg_cands[0] if cfg_cands else ""
                    if role == "discovered":
                        discovered_used = True
                        address_changed = True
                    elif primary_url and url != primary_url:
                        address_changed = True
                    break

                except urllib.error.HTTPError as he:
                    if he.code == 410:
                        saw_410_url = url
                        err_m = f"HTTP 410: {he.reason}"
                        attempt_errors.append(f"{url}: {err_m}")
                        routes_tried.append({"role": role, "url": url, "error": err_m})
                        _maybe_run_discovery()
                        continue
                    if he.code == 404:
                        err_m = f"HTTP 404: {he.reason}"
                        rejection_reason = err_m
                        attempt_errors.append(f"{url}: {err_m}")
                        routes_tried.append({"role": role, "url": url, "error": err_m})
                        _maybe_run_discovery()
                        continue
                    if he.code == 403 and "domain rejected" not in str(he).lower():
                        if check_domain_allowed(url, effective_domains):
                            logger.info("Source %s: HTTP 403 with %s on %s; retrying once with browser User-Agent.", source_id, USER_AGENT, url)
                            log_source_event(source_id, "USER_AGENT_FALLBACK", url, url, count_before, count_before, hash_before, hash_before, f"HTTP 403 with {USER_AGENT}; retrying once with browser User-Agent")
                            try:
                                req_fb = urllib.request.Request(url, headers={"User-Agent": BROWSER_USER_AGENT})
                                with opener.open(req_fb, timeout=25) as resp_fb:
                                    fb_final_url = resp_fb.geturl()
                                    if not check_domain_allowed(fb_final_url, effective_domains):
                                        rejection_reason = f"Redirect domain rejected: '{fb_final_url}'"
                                        validation_rejected = True
                                        routes_tried.append({"role": role, "url": url, "error": rejection_reason})
                                        continue
                                    last_modified_hdr = resp_fb.headers.get("Last-Modified")
                                    with open(tmp_path, "wb") as out_f:
                                        shutil.copyfileobj(resp_fb, out_f)
                                with open(tmp_path, "rb") as chk_f:
                                    if _is_bot_challenge(chk_f.read(8192)):
                                        saw_403_url = url
                                        err_m = "bot challenge detected"
                                        routes_tried.append({"role": role, "url": url, "error": err_m})
                                        attempt_errors.append(f"{url}: {err_m}")
                                        continue
                                _normalize_fallback_to_csv(tmp_path, fb_final_url, spec)
                                is_valid, v_msg, count_after = validate_file(tmp_path, spec, last_good_count=count_before)
                                if is_valid:
                                    downloaded_tmp = tmp_path
                                    successful_url = fb_final_url
                                    successful_role = role
                                    if cfg_cands and url != cfg_cands[0]:
                                        address_changed = True
                                    break
                            except urllib.error.HTTPError as he2:
                                if he2.code != 403:
                                    rejection_reason = f"HTTP {he2.code}: {he2.reason}"
                                    attempt_errors.append(f"{url}: {rejection_reason}")
                                    routes_tried.append({"role": role, "url": url, "error": rejection_reason})
                                    continue
                            except Exception as fb_ex:
                                rejection_reason = str(fb_ex)
                                attempt_errors.append(f"{url}: {rejection_reason}")
                                routes_tried.append({"role": role, "url": url, "error": rejection_reason})
                                continue
                        saw_403_url = url
                        err_m = "HTTP 403 Forbidden"
                        routes_tried.append({"role": role, "url": url, "error": err_m})
                        attempt_errors.append(f"{url}: {err_m}")
                        continue
                    if he.code == 429:
                        retry_after = he.headers.get("Retry-After", "60") if hasattr(he, "headers") else "60"
                        rejection_reason = f"HTTP 429 Rate Limited (Retry-After: {retry_after}s)"
                        log_source_event(source_id, "RATE_LIMITED_429", url, "", count_before, count_before, hash_before, hash_before, rejection_reason)
                        delay_s = min(int(retry_after), 10) if str(retry_after).strip().isdigit() else 2
                        if delay_s > 0:
                            time.sleep(delay_s)
                            try:
                                req_retry = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                                with opener.open(req_retry, timeout=25) as resp_retry:
                                    with open(tmp_path, "wb") as out_f:
                                        shutil.copyfileobj(resp_retry, out_f)
                                    _normalize_fallback_to_csv(tmp_path, resp_retry.geturl(), spec)
                                    is_valid, v_msg, count_after = validate_file(tmp_path, spec, last_good_count=count_before)
                                    if is_valid:
                                        downloaded_tmp = tmp_path
                                        successful_url = resp_retry.geturl()
                                        break
                            except (OSError, urllib.error.URLError, ValueError) as exc:
                                logger.warning("Retry after 429 failed for %s: %s", url, exc)
                    elif 500 <= he.code < 600:
                        # Exponential backoff retry once
                        time.sleep(1.0)
                        try:
                            req_retry = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                            with opener.open(req_retry, timeout=25) as resp_retry:
                                with open(tmp_path, "wb") as out_f:
                                    shutil.copyfileobj(resp_retry, out_f)
                                _normalize_fallback_to_csv(tmp_path, resp_retry.geturl(), spec)
                                is_valid, v_msg, count_after = validate_file(tmp_path, spec, last_good_count=count_before)
                                if is_valid:
                                    downloaded_tmp = tmp_path
                                    successful_url = resp_retry.geturl()
                                    break
                        except Exception:
                            rejection_reason = f"HTTP {he.code}: {he.reason} (server error, backoff exhausted)"
                    else:
                        if "domain rejected" in str(he).lower():
                            validation_rejected = True
                        rejection_reason = f"HTTP {he.code}: {he.reason}"
                        attempt_errors.append(f"{url}: {rejection_reason}")
                except urllib.error.HTTPError as he:
                    if source_id == "eu_csl" and he.code in (301, 302, 303, 307, 308, 401, 403):
                        err_m = "EU Financial Sanctions Database requires a personal EU Login crawler token (webgate.ec.europa.eu/fsd/fsf#!/files) or manual XML import"
                    else:
                        err_m = str(he)
                    attempt_errors.append(f"{url}: {err_m}")
                    routes_tried.append({"role": role, "url": url, "error": err_m})
                    continue
                except Exception as e:
                    if "domain rejected" in str(e).lower():
                        validation_rejected = True
                    rejection_reason = str(e)
                    attempt_errors.append(f"{url}: {rejection_reason}")

            if attempt_errors and not downloaded_tmp:
                rejection_reason = " | ".join(attempt_errors)

            # 4. Handle Outcome
            now_iso = datetime.now(timezone.utc).isoformat()
            if downloaded_tmp and downloaded_tmp.is_file() and successful_url:
                # Atomic swap: archive previous version, write staged tmp in target dir, os.replace
                archive_version(source_id, current_file)
                current_file.parent.mkdir(parents=True, exist_ok=True)
                staged_tmp = current_file.with_suffix(current_file.suffix + ".tmp")
                shutil.copy2(downloaded_tmp, staged_tmp)
                _windows_safe_replace(staged_tmp, current_file)

                # Section 2.5: Download OFAC companion alt.csv and include in fingerprint
                companion_hashes = [compute_sha256(current_file)]
                if source_id == "us_ofac":
                    alt_target = current_file.parent / "us_ofac_alt.csv"
                    alt_url = re.sub(r"sdn\.csv$", "alt.csv", successful_url, flags=re.IGNORECASE)
                    if alt_url != successful_url and check_domain_allowed(alt_url, allowed_domains):
                        try:
                            alt_req = urllib.request.Request(alt_url, headers={"User-Agent": USER_AGENT})
                            alt_opener = urllib.request.build_opener(SafeRedirectHandler(allowed_domains))
                            with alt_opener.open(alt_req, timeout=25) as alt_resp:
                                alt_tmp = current_file.parent / "us_ofac_alt.csv.tmp"
                                with open(alt_tmp, "wb") as af:
                                    shutil.copyfileobj(alt_resp, af)
                                if alt_tmp.stat().st_size > 1000:
                                    _windows_safe_replace(alt_tmp, alt_target)
                                elif alt_tmp.is_file():
                                    alt_tmp.unlink()
                        except Exception as alt_ex:
                            logger.warning("OFAC companion alt.csv download failed: %s", alt_ex)
                    if alt_target.is_file():
                        companion_hashes.append(compute_sha256(alt_target))
                    cons_target = current_file.parent / "us_ofac_cons.xml"
                    if cons_target.is_file():
                        companion_hashes.append(compute_sha256(cons_target))

                new_hash = companion_hashes[0] if len(companion_hashes) == 1 else hashlib.sha256(":".join(companion_hashes).encode("utf-8")).hexdigest()
                new_count = count_records(current_file, spec.get("expected", {}).get("format", "csv"))
                pub_date, pub_date_src = extract_publication_date(
                    source_id, current_file, http_last_modified=last_modified_hdr
                )

                new_state = STATE_ADDRESS_CHANGED if address_changed else STATE_OK
                if discovered_used:
                    old_u = cfg_cands[0] if cfg_cands else ""
                    note = f"Source address changed (found automatically): {successful_url}"
                    current_state["learned_url"] = successful_url
                    log_source_event(
                        source=source_id,
                        event="FILE_MOVED",
                        old_url=old_u,
                        new_url=successful_url,
                        count_before=count_before,
                        count_after=new_count,
                        hash_before=hash_before,
                        hash_after=new_hash,
                        message=f"file moved: {old_u} -> {successful_url}",
                    )
                elif successful_role not in ("primary", "learned"):
                    note = f"List verified and updated (via {successful_role}: {successful_url})"
                elif address_changed:
                    note = f"Source address changed to {successful_url}"
                else:
                    note = "List verified and updated"

                current_state["route_role"] = successful_role
                current_state["route_used"] = successful_url
                current_state["routes_tried"] = routes_tried
                if last_vres:
                    current_state["last_delta"] = {
                        "added": last_vres.get("added_count", 0),
                        "removed": last_vres.get("removed_count", 0),
                        "changed": last_vres.get("changed_count", 0),
                    }
                    if last_vres.get("info_messages"):
                        info_str = "; ".join(last_vres["info_messages"])
                        note = f"{note} ({info_str})"
                        if last_vres.get("format_changed"):
                            log_source_event(source_id, "FORMAT_CHANGED", successful_url, successful_url, count_before, new_count, hash_before, new_hash, info_str)

                # Item 3: Automatic FATF cross-check against IFSCA, RBI, and Singapore MinLaw on FATF refresh
                cc_extra: Dict[str, Any] = {}
                if source_id == "fatf_jurisdictions":
                    try:
                        from modules.fatf.republication import fetch_and_cross_check_fatf
                        fatf_payload = json.loads(current_file.read_text(encoding="utf-8"))
                        cc_res = fetch_and_cross_check_fatf(fatf_payload, spec.get("cross_check_sources"))
                        cc_extra = {
                            "cross_check_status": cc_res.get("status", ""),
                            "cross_check_note": cc_res.get("label", ""),
                            "cross_check_discrepancies": cc_res.get("discrepancies", []),
                            "statement_date": fatf_payload.get("statement_date", ""),
                            "notice_date": fatf_payload.get("notice_date", ""),
                        }
                        if cc_res.get("source_state_override") == STATE_UPDATE_DUE_REVIEW:
                            new_state = STATE_UPDATE_DUE_REVIEW
                            note = cc_res.get("label", "FATF lists differ between sources: review")
                        elif cc_res.get("label"):
                            note = cc_res["label"]
                        log_source_event(
                            source=source_id,
                            event=f"CROSS_CHECK_{cc_res.get('status', 'UNKNOWN')}",
                            old_url=successful_url,
                            new_url="",
                            count_before=new_count,
                            count_after=new_count,
                            hash_before=new_hash,
                            hash_after=new_hash,
                            message=cc_res.get("label", ""),
                        )
                    except Exception as cc_ex:
                        logger.warning("FATF cross-check failed: %s", cc_ex)
                        cc_extra = {
                            "cross_check_status": "NOT_COMPLETED",
                            "cross_check_note": f"Cross-check not completed ({cc_ex})",
                        }

                current_state.update({
                    "state": new_state,
                    "publication_date": pub_date,
                    "publication_date_source": pub_date_src,
                    "downloaded_at": now_iso,
                    "last_verified_at": now_iso,
                    "record_count": new_count,
                    "sha256": new_hash,
                    "active_url": successful_url,
                    "note": note,
                    "last_error": None,
                    **cc_extra,
                })
                save_sources_state(self.state)

                # Section 2.9 & 2.10: Rebuild ONLY this source's raw index and records cache if content changed
                if new_hash != hash_before:
                    try:
                        from modules.raw_search.indexer import rebuild_source_raw_index
                        rebuild_source_raw_index(source_id)
                    except Exception as idx_ex:
                        logger.warning("Incremental raw index rebuild failed for %s: %s", source_id, idx_ex)
                    try:
                        from modules.common.records_store import rebuild_source_records_cache
                        rebuild_source_records_cache(source_id, content_hash=compute_sha256(current_file))
                    except Exception as rec_ex:
                        logger.warning("Incremental records cache rebuild failed for %s: %s", source_id, rec_ex)

                log_source_event(
                    source=source_id,
                    event="REFRESH_SUCCESS" if not address_changed else "ADDRESS_CHANGED",
                    old_url=spec.get("candidate_urls", [""])[0],
                    new_url=successful_url,
                    count_before=count_before,
                    count_after=new_count,
                    hash_before=hash_before,
                    hash_after=new_hash,
                    message=note,
                )
                return new_state, note

            # If download or validation failed:
            if saw_410_url and not validation_rejected:
                current_state["state"] = STATE_CLOSED_SUSPECTED
                current_state["note"] = f"Download endpoint returned HTTP 410 Gone ({saw_410_url})"
                current_state["routes_tried"] = routes_tried
                log_source_event(source_id, "CLOSED_SUSPECTED", saw_410_url, "", count_before, count_before, hash_before, hash_before, current_state["note"])
                save_sources_state(self.state)
                return STATE_CLOSED_SUSPECTED, current_state["note"]

            if saw_403_url and not validation_rejected:
                current_state["state"] = STATE_UPDATE_NEEDS_HELP
                current_state["note"] = f"Update needs help (HTTP 403 / access check). Download directly from official site: {spec.get('verify_url') or saw_403_url}"
                current_state["routes_tried"] = routes_tried
                log_source_event(source_id, "UPDATE_NEEDS_HELP", saw_403_url, "", count_before, count_before, hash_before, hash_before, current_state["note"])
                save_sources_state(self.state)
                return STATE_UPDATE_NEEDS_HELP, current_state["note"]

            if current_file.is_file() and current_file.stat().st_size > 0:
                # Check if last good copy is within max_age_days
                max_age = spec.get("max_age_days", 7)
                last_v_str = current_state.get("last_verified_at", "")
                age_days = 0.0
                if last_v_str:
                    try:
                        lv_dt = datetime.fromisoformat(last_v_str.replace("Z", "+00:00"))
                        age_days = (datetime.now(timezone.utc) - lv_dt).total_seconds() / 86400.0
                    except (ValueError, TypeError) as exc:
                        logger.debug("Invalid last_verified_at timestamp during refresh of %s: %s", source_id, exc)

                if validation_rejected or (rejection_reason and ("validation" in rejection_reason.lower() or "outside allowed range" in str(rejection_reason).lower() or "missing required" in str(rejection_reason).lower() or "rejected" in str(rejection_reason).lower())):
                    new_state = STATE_UPDATE_REJECTED
                    note = f"Update rejected ({rejection_reason}); using copy dated {current_state.get('publication_date', 'Not stated by publisher')}"
                elif age_days > max_age:
                    new_state = STATE_STALE
                    note = f"No working route: administrator review needed ({int(age_days)} days old; tried: {rejection_reason})"
                else:
                    new_state = STATE_OFFLINE_NOTE
                    note = f"Could not check for updates ({rejection_reason}); using copy dated {current_state.get('publication_date', 'Not stated by publisher')}"

                current_state["state"] = new_state
                current_state["note"] = note
                current_state["last_error"] = rejection_reason
                current_state["routes_tried"] = routes_tried
                save_sources_state(self.state)

                log_source_event(
                    source=source_id,
                    event=new_state,
                    old_url=spec.get("candidate_urls", [""])[0],
                    new_url="",
                    count_before=count_before,
                    count_after=count_before,
                    hash_before=hash_before,
                    hash_after=hash_before,
                    message=note,
                )
                return new_state, note

            # No copy exists at all
            current_state["state"] = STATE_FAILED_NO_COPY
            current_state["note"] = f"No working route: administrator review needed ({rejection_reason})"
            current_state["last_error"] = rejection_reason
            current_state["routes_tried"] = routes_tried
            save_sources_state(self.state)
            log_source_event(source_id, "FAILED_NO_COPY", "", "", 0, 0, "", "", current_state["note"])
            return STATE_FAILED_NO_COPY, current_state["note"]

    # ------------------------------------------------------------------
    # Administrator-approved domains, routes, and learned URLs
    # ------------------------------------------------------------------

    def approve_publisher_domain(
        self, domain: str, reason: str, actor: str, is_admin: bool = True
    ) -> Tuple[bool, str]:
        if not is_admin:
            log_source_event("admin", "ADMIN_DENIED", "", "", 0, 0, "", "", f"Non-admin {actor} attempted domain approval: {domain}")
            return False, "Administrator privileges required."
        if not str(reason or "").strip():
            return False, "A reason is required to approve a publisher domain."
        clean_dom = str(domain or "").strip().lower().lstrip(".")
        if not clean_dom or "." not in clean_dom:
            return False, "Invalid publisher domain."
        data = load_admin_routes()
        data["approved_domains"][clean_dom] = {
            "approved_by": actor,
            "approved_at": datetime.now(timezone.utc).isoformat(),
            "reason": reason.strip(),
        }
        save_admin_routes(data)
        log_source_event("admin", "ADMIN_DOMAIN_APPROVED", "", clean_dom, 0, 0, "", "", f"Approved by {actor}: {reason.strip()}")
        return True, f"Domain '{clean_dom}' approved."

    def add_admin_route(
        self,
        source_id: str,
        url: str,
        reason: str,
        actor: str,
        is_admin: bool = True,
        validate_now: bool = True,
    ) -> Tuple[bool, str]:
        if not is_admin:
            log_source_event(source_id, "ADMIN_DENIED", "", url, 0, 0, "", "", f"Non-admin {actor} attempted to add route")
            return False, "Administrator privileges required."
        if not str(reason or "").strip():
            return False, "A reason is required to add a route."
        spec = self.registry.get(source_id)
        if not spec:
            return False, f"Unknown source '{source_id}'."

        data = load_admin_routes()
        allowed = list(spec.get("allowed_domains", [])) + list(data.get("approved_domains", {}).keys())
        if not check_domain_allowed(url, allowed):
            return False, f"Domain for '{url}' is not in approved publisher domains."

        if validate_now:
            current_state = self.get_source_state(source_id)
            count_before = current_state.get("record_count", 0)
            with tempfile.TemporaryDirectory() as td:
                tmp_p = Path(td) / f"{source_id}_admin_test.tmp"
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                    opener = urllib.request.build_opener(SafeRedirectHandler(allowed))
                    with opener.open(req, timeout=25) as resp:
                        if not check_domain_allowed(resp.geturl(), allowed):
                            return False, "Redirect domain not approved."
                        with open(tmp_p, "wb") as f:
                            shutil.copyfileobj(resp, f)
                    _normalize_fallback_to_csv(tmp_p, url, spec)
                    ok, v_msg, _ = validate_file(tmp_p, spec, last_good_count=count_before)
                    if not ok:
                        return False, f"Route file failed validation: {v_msg}"
                except Exception as exc:
                    return False, f"Route verification failed: {exc}"

        routes_list = data["routes"].setdefault(source_id, [])
        if not any(r.get("url") == url for r in routes_list if isinstance(r, dict)):
            routes_list.append({
                "url": url,
                "role": "admin",
                "added_by": actor,
                "added_at": datetime.now(timezone.utc).isoformat(),
                "reason": reason.strip(),
            })
        save_admin_routes(data)
        log_source_event(source_id, "ADMIN_ROUTE_ADDED", "", url, 0, 0, "", "", f"Added by {actor}: {reason.strip()}")
        return True, f"Route added and validated for {source_id}."

    def remove_admin_route(
        self, source_id: str, url: str, reason: str, actor: str, is_admin: bool = True
    ) -> Tuple[bool, str]:
        if not is_admin:
            return False, "Administrator privileges required."
        data = load_admin_routes()
        before = len(data["routes"].get(source_id, []))
        data["routes"][source_id] = [r for r in data["routes"].get(source_id, []) if r.get("url") != url]
        if len(data["routes"][source_id]) == before:
            return False, "Route not found."
        save_admin_routes(data)
        log_source_event(source_id, "ADMIN_ROUTE_REMOVED", url, "", 0, 0, "", "", f"Removed by {actor}: {reason.strip()}")
        return True, "Route removed."

    def pin_learned_url(
        self, source_id: str, url: str, actor: str, reason: str = "", is_admin: bool = True
    ) -> Tuple[bool, str]:
        if not is_admin:
            return False, "Administrator privileges required."
        data = load_admin_routes()
        data["pinned_urls"][source_id] = url
        save_admin_routes(data)
        log_source_event(source_id, "ADMIN_URL_PINNED", "", url, 0, 0, "", "", f"Pinned by {actor}: {reason}")
        return True, f"Pinned URL for {source_id}."

    def reject_learned_url(
        self, source_id: str, url: str, actor: str, reason: str = "", is_admin: bool = True
    ) -> Tuple[bool, str]:
        if not is_admin:
            return False, "Administrator privileges required."
        data = load_admin_routes()
        rej = data["rejected_urls"].setdefault(source_id, [])
        if url not in rej:
            rej.append(url)
        if data["pinned_urls"].get(source_id) == url:
            data["pinned_urls"].pop(source_id, None)
        st = self.state.get(source_id, {})
        if st.get("learned_url") == url:
            st.pop("learned_url", None)
            save_sources_state(self.state)
        save_admin_routes(data)
        log_source_event(source_id, "ADMIN_URL_REJECTED", url, "", 0, 0, "", "", f"Rejected by {actor}: {reason}")
        return True, f"Rejected URL for {source_id}."

    # ------------------------------------------------------------------
    # Part B3: Admin approve / reject held update
    # ------------------------------------------------------------------

    def approve_held_update(
        self, source_id: str, actor: str, reason: str = "", is_admin: bool = True
    ) -> Tuple[bool, str]:
        if not is_admin:
            log_source_event(source_id, "ADMIN_DENIED", "", "", 0, 0, "", "", f"Non-admin {actor} attempted to approve held update")
            return False, "Administrator privileges required."
        st = self.state.get(source_id) or {}
        held = st.get("held_update")
        if not held or not held.get("staged_path"):
            return False, "No held update found for this source."
        staged = Path(held["staged_path"])
        if not staged.is_file():
            return False, "Staged held file no longer exists."

        current_file = get_source_file_path(source_id)
        archive_version(source_id, current_file)
        current_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(staged, current_file)
        try:
            staged.unlink()
        except OSError:
            pass

        now_iso = datetime.now(timezone.utc).isoformat()
        new_hash = compute_sha256(current_file)
        new_count = held.get("new_count", 0)
        st.update({
            "state": STATE_OK,
            "sha256": new_hash,
            "record_count": new_count,
            "downloaded_at": now_iso,
            "last_verified_at": now_iso,
            "note": f"Held update approved by {actor}: {reason}".strip(": "),
        })
        st.pop("held_update", None)
        self.state[source_id] = st
        save_sources_state(self.state)
        log_source_event(source_id, "HELD_UPDATE_APPROVED", "", held.get("url", ""), held.get("old_count", 0), new_count, "", new_hash, st["note"])
        return True, st["note"]

    def reject_held_update(
        self, source_id: str, actor: str, reason: str = "", is_admin: bool = True
    ) -> Tuple[bool, str]:
        if not is_admin:
            log_source_event(source_id, "ADMIN_DENIED", "", "", 0, 0, "", "", f"Non-admin {actor} attempted to reject held update")
            return False, "Administrator privileges required."
        st = self.state.get(source_id) or {}
        held = st.get("held_update")
        if not held:
            return False, "No held update found for this source."
        staged = Path(held.get("staged_path", ""))
        if staged.is_file():
            try:
                staged.unlink()
            except OSError:
                pass
        st["state"] = STATE_UPDATE_REJECTED
        st["note"] = f"Held update rejected by {actor}: {reason}".strip(": ")
        st.pop("held_update", None)
        self.state[source_id] = st
        save_sources_state(self.state)
        log_source_event(source_id, "HELD_UPDATE_REJECTED", "", held.get("url", ""), held.get("old_count", 0), held.get("new_count", 0), "", "", st["note"])
        return True, st["note"]

    def import_source_file(
        self,
        source_id: str,
        file_bytes_or_path: Any,
        filename: str = "",
        provenance_notes: str = "",
        rebuild_index: bool = True,
        actor: str = "",
        stated_route: str = "",
        is_admin: Optional[bool] = None,
    ) -> Tuple[bool, str]:
        """
        Administrator-assisted import of a downloaded source file.
        Refuses non-administrators, performs full validation (admins cannot skip validation),
        creates 3-version archive, performs atomic swap, updates sources_state.json,
        and logs user, time, file name, SHA-256, stated route, and validation result.
        """
        from modules.common.admin_auth import get_current_windows_user, is_current_user_admin

        resolved_actor = actor or get_current_windows_user()
        allowed_admin = is_current_user_admin() if is_admin is None else bool(is_admin)
        if not allowed_admin:
            msg = f"Administrator privileges required to import list files (user: {resolved_actor})."
            log_source_event(
                source=source_id,
                event="ADMIN_IMPORT_DENIED",
                old_url=stated_route,
                new_url=f"local_import://{filename or 'uploaded_file'}",
                count_before=0,
                count_after=0,
                hash_before="",
                hash_after="",
                message=msg,
            )
            return False, msg

        spec = self.registry.get(source_id)
        if not spec:
            return False, f"Unknown source ID: '{source_id}'"

        current_file = get_source_file_path(source_id)
        current_state = self.get_source_state(source_id)

        # Reference cross-check and manually verified country-flag sources
        if spec.get("parser") in ("reference_cross_check", "country_risk_flag_manual"):
            now_iso = datetime.now(timezone.utc).isoformat()
            note = (
                "Country risk flag active (manually verified list)."
                if spec.get("parser") == "country_risk_flag_manual"
                else "Reference cross-check active; official landing page verified."
            )
            update_fields = {
                "state": STATE_OK,
                "last_verified_at": now_iso,
                "note": note,
                "last_error": None,
            }
            if spec.get("publication_date"):
                update_fields["publication_date"] = str(spec["publication_date"])
            current_state.update(update_fields)
            save_sources_state(self.state)
            return True, current_state["note"]
        count_before = current_state.get("record_count", 0)
        hash_before = current_state.get("sha256", "")

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir) / (filename or f"{source_id}_import.tmp")
            if isinstance(file_bytes_or_path, (str, Path)):
                shutil.copy2(file_bytes_or_path, tmp_path)
            else:
                with open(tmp_path, "wb") as f:
                    f.write(file_bytes_or_path)

            is_valid, v_msg, count_after = validate_file(tmp_path, spec, last_good_count=count_before)
            if not is_valid:
                log_source_event(
                    source=source_id,
                    event="ADMIN_IMPORT_VALIDATION_FAILED",
                    old_url=stated_route,
                    new_url=f"local_import://{filename or 'uploaded_file'}",
                    count_before=count_before,
                    count_after=count_after,
                    hash_before=hash_before,
                    hash_after="",
                    message=f"Admin {resolved_actor} import failed validation: {v_msg}",
                )
                return False, f"File validation failed: {v_msg}"

            # Valid! Archive previous version and atomic swap
            archive_version(source_id, current_file)
            current_file.parent.mkdir(parents=True, exist_ok=True)
            staged_tmp = current_file.with_suffix(current_file.suffix + ".tmp")
            shutil.copy2(tmp_path, staged_tmp)
            _windows_safe_replace(staged_tmp, current_file)

        new_hash = compute_sha256(current_file)
        pub_date, pub_date_src = extract_publication_date(source_id, current_file)
        now_iso = datetime.now(timezone.utc).isoformat()
        route_note = stated_route or spec.get("verify_url") or spec.get("landing_page") or "manual_upload"
        note = (
            f"User-assisted import on {now_iso[:10]} by {resolved_actor} "
            f"(file={filename or 'uploaded_file'}, route={route_note}, sha256={new_hash[:12]}...): "
            f"{provenance_notes or 'Official publication imported'}"
        )

        current_state.update({
            "state": STATE_OK,
            "publication_date": pub_date,
            "publication_date_source": pub_date_src,
            "downloaded_at": now_iso,
            "last_verified_at": now_iso,
            "record_count": count_after,
            "sha256": new_hash,
            "note": note,
            "last_error": None,
            "last_import": {
                "user": resolved_actor,
                "time": now_iso,
                "filename": filename or "uploaded_file",
                "sha256": new_hash,
                "stated_route": route_note,
                "validation_result": "OK",
            },
        })
        save_sources_state(self.state)

        log_source_event(
            source=source_id,
            event="USER_IMPORT_SUCCESS",
            old_url=route_note,
            new_url=f"local_import://{filename or 'uploaded_file'}",
            count_before=count_before,
            count_after=count_after,
            hash_before=hash_before,
            hash_after=new_hash,
            message=note,
        )

        if rebuild_index:
            try:
                from modules.raw_search.indexer import rebuild_source_raw_index
                rebuild_source_raw_index(source_id)
            except Exception as e:
                logger.warning(f"Error rebuilding raw index post-manual-import: {e}")

            try:
                from modules.common.records_store import rebuild_source_records_cache
                rebuild_source_records_cache(source_id, content_hash=compute_sha256(current_file))
            except Exception as e:
                logger.warning(f"Error rebuilding records cache post-manual-import: {e}")

            try:
                from modules.engine_client.client import reset_python_engine
                reset_python_engine()
            except Exception as e:
                logger.warning(f"Error resetting python engine post-manual-import: {e}")

        return True, f"Successfully imported {source_id}: {count_after} records verified."

    def refresh_all(
        self,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
    ) -> Dict[str, Tuple[str, str]]:
        """Refresh all configured sources and trigger index rebuild."""
        results = {}
        total = len(self.registry)
        for idx, s_id in enumerate(self.registry.keys(), 1):
            if progress_callback:
                progress_callback(idx, total, f"Refreshing {s_id}...")
            st, msg = self.refresh_source(s_id)
            results[s_id] = (st, msg)

        # Trigger background rebuild of text search index
        try:
            from modules.raw_search.indexer import build_full_raw_index
            build_full_raw_index()
        except Exception as e:
            logger.warning(f"Error rebuilding raw index post-refresh: {e}")

        # Trigger reload of Python screening engine
        try:
            from modules.engine_client.client import reset_python_engine
            reset_python_engine()
        except Exception as e:
            logger.warning(f"Error resetting python engine post-refresh: {e}")

        # Item 4: Run 6-route e-Gazette UAPA tracker after refresh
        try:
            self.run_egazette_check()
        except Exception as e:
            logger.warning(f"e-Gazette tracker check failed post-refresh: {e}")

        return results

    def run_early_signal_checks(self, fetcher: Optional[Any] = None) -> Dict[str, Any]:
        """Run B3 early-signal trackers for UN, OFAC, and UK without editing data."""
        from modules.common.early_signal_trackers import (
            check_ofac_early_signal,
            check_uk_early_signal,
            check_un_early_signal,
        )
        un_date = str(self.get_source_state("un_csl").get("publication_date") or "")
        ofac_date = str(self.get_source_state("us_ofac").get("publication_date") or "")
        uk_date = str(self.get_source_state("uk_csl").get("publication_date") or "")
        results = {
            "un_csl": check_un_early_signal(un_date, fetcher=fetcher),
            "us_ofac": check_ofac_early_signal(ofac_date, fetcher=fetcher),
            "uk_csl": check_uk_early_signal(uk_date, fetcher=fetcher),
        }
        self.state["early_signal_trackers"] = results
        save_sources_state(self.state)
        return results

    def run_egazette_check(self, fetcher: Optional[Any] = None, routes_cfg: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """Run the e-Gazette UAPA tracker and record findings in state + source_events."""
        from modules.india.mha_discovery import run_egazette_tracker

        mha_ids = ("in_mha_first_schedule", "in_mha_fourth_schedule", "in_mha_unlawful_assoc")
        dates = [
            str(self.get_source_state(mid).get("publication_date") or "")
            for mid in mha_ids
        ]
        valid_dates = [d for d in dates if re.match(r"^\d{4}-\d{2}-\d{2}$", d)]
        last_copy_date = max(valid_dates) if valid_dates else ""

        confirmed_list = list(self.state.get("egazette_confirmed") or [])
        res = run_egazette_tracker(
            last_copy_date=last_copy_date,
            routes_cfg=routes_cfg,
            fetcher=fetcher,
            confirmed_notifications=confirmed_list,
        )
        self.state["egazette_tracker"] = {
            "status": res["status"],
            "update_due": res["update_due"],
            "needs_help": res["needs_help"],
            "covered_by_mha_copy": res.get("covered_by_mha_copy"),
            "last_checked": res["last_checked"],
            "last_notification_date_seen": res["last_notification_date_seen"],
            "last_notification_title_seen": res.get("last_notification_title_seen", ""),
            "last_notification_so_seen": res.get("last_notification_so_seen", ""),
            "newer_findings": res.get("newer_findings") or [],
            "route_used": res["route_used"],
            "banner": res["banner"],
            "message": res["message"],
            "tried": res["tried"],
        }
        if res["status"] == "UPDATE_DUE":
            for mid in mha_ids:
                st = self.get_source_state(mid)
                st["state"] = "UPDATE_DUE"
                st["note"] = res["message"]
                self.state[mid] = st
        else:
            for mid in mha_ids:
                st = self.get_source_state(mid)
                if st.get("state") == "UPDATE_DUE":
                    st["state"] = STATE_OK
                    st["note"] = res["message"]
                    self.state[mid] = st
        save_sources_state(self.state)
        log_source_event(
            source="egazette_tracker",
            event=f"EGAZETTE_{res['status']}",
            old_url="",
            new_url=res.get("route_used", ""),
            count_before=0,
            count_after=len(res.get("findings") or []),
            hash_before="",
            hash_after="",
            message=res["message"],
        )
        return res

    def confirm_egazette_checked(
        self,
        user_name: str,
        note: str = "I checked, nothing new",
        notifications: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """User-assisted confirmation when e-Gazette tracker is blocked or flagged."""
        now_iso = datetime.now(timezone.utc).isoformat()
        prev_tracker = self.state.get("egazette_tracker") or {}
        confirmed = list(self.state.get("egazette_confirmed") or [])

        to_confirm = list(notifications or prev_tracker.get("newer_findings") or [])
        if not to_confirm and prev_tracker.get("last_notification_date_seen"):
            to_confirm = [{
                "date": prev_tracker.get("last_notification_date_seen", ""),
                "title": prev_tracker.get("last_notification_title_seen", ""),
                "so_number": prev_tracker.get("last_notification_so_seen", ""),
            }]

        existing_keys = {
            (c.get("date", ""), (c.get("so_number") or "").upper(), (c.get("title") or "").strip().lower())
            for c in confirmed
        }
        for item in to_confirm:
            key = (
                (item.get("date") or "").strip(),
                (item.get("so_number") or "").strip().upper(),
                (item.get("title") or "").strip().lower(),
            )
            if any(key) and key not in existing_keys:
                confirmed.append({
                    "date": key[0],
                    "so_number": (item.get("so_number") or "").strip(),
                    "title": (item.get("title") or "").strip(),
                    "confirmed_by": user_name,
                    "confirmed_at": now_iso,
                    "note": note,
                })
                existing_keys.add(key)

        self.state["egazette_confirmed"] = confirmed
        self.state["egazette_tracker"] = {
            "status": STATE_OK,
            "update_due": False,
            "needs_help": False,
            "last_checked": now_iso,
            "last_notification_date_seen": prev_tracker.get("last_notification_date_seen", ""),
            "last_notification_title_seen": prev_tracker.get("last_notification_title_seen", ""),
            "last_notification_so_seen": prev_tracker.get("last_notification_so_seen", ""),
            "route_used": "user_assisted",
            "banner": "",
            "message": f"User confirmed ({user_name}): {note}",
            "checked_by": user_name,
        }
        for mid in ("in_mha_first_schedule", "in_mha_fourth_schedule", "in_mha_unlawful_assoc"):
            st = self.get_source_state(mid)
            if st.get("state") == "UPDATE_DUE":
                st["state"] = STATE_OK
                st["note"] = f"User confirmed ({user_name}): {note}"
                self.state[mid] = st
        save_sources_state(self.state)
        log_source_event(
            source="egazette_tracker",
            event="USER_CONFIRMED",
            old_url="",
            new_url="user_assisted",
            count_before=0,
            count_after=len(confirmed),
            hash_before="",
            hash_after="",
            message=f"User {user_name}: {note}",
        )

    def check_and_refresh_expired(
        self,
        current_time: Optional[datetime] = None,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
    ) -> Dict[str, Tuple[str, str]]:
        """
        Check all sources; if last_verified_at is >= check_interval_hours ago,
        trigger a refresh for that source. If < check_interval_hours, no refresh.
        """
        now = current_time or datetime.now(timezone.utc)
        interval_hours = get_source_check_interval_hours()
        results = {}
        any_refreshed = False

        for s_id in self.registry:
            entry = self.get_source_state(s_id)
            last_v_str = entry.get("last_verified_at", "")
            needs_refresh = False
            if not last_v_str:
                needs_refresh = True
            else:
                try:
                    lv_dt = datetime.fromisoformat(last_v_str.replace("Z", "+00:00"))
                    age_hours = (now - lv_dt).total_seconds() / 3600.0
                    if age_hours >= interval_hours:
                        needs_refresh = True
                except Exception:
                    needs_refresh = True

            if needs_refresh:
                if progress_callback:
                    progress_callback(len(results) + 1, len(self.registry), f"Auto-refreshing {s_id}...")
                st, msg = self.refresh_source(s_id)
                results[s_id] = (st, msg)
                any_refreshed = True

        if any_refreshed:
            try:
                from modules.raw_search.indexer import build_full_raw_index
                build_full_raw_index()
            except Exception as e:
                logger.warning(f"Error rebuilding raw index post-auto-refresh: {e}")
            try:
                from modules.engine_client.client import reset_python_engine
                reset_python_engine()
            except Exception as e:
                logger.warning(f"Error resetting python engine post-auto-refresh: {e}")

        # Run e-Gazette tracker if > check_interval_hours since last check
        eg_state = self.state.get("egazette_tracker") or {}
        eg_last = eg_state.get("last_checked", "")
        eg_due = True
        if eg_last:
            try:
                eg_dt = datetime.fromisoformat(eg_last.replace("Z", "+00:00"))
                eg_due = ((now - eg_dt).total_seconds() / 3600.0) >= interval_hours
            except (ValueError, TypeError):
                eg_due = True
        if eg_due:
            try:
                self.run_egazette_check()
            except Exception as e:
                logger.warning(f"Error running scheduled e-Gazette tracker: {e}")

        return results


# Background worker for long sessions
_bg_refresh_thread: Optional[threading.Thread] = None
_bg_refresh_stop_event: Optional[threading.Event] = None


def start_periodic_source_refresh_worker(
    interval_seconds: int = 3600,
    warmup_seconds: Optional[int] = None,
    source_manager: Optional[SourceManager] = None,
) -> None:
    """
    Start background thread for long-running sessions.
    Checks once an hour (or custom interval) whether any source is past 24 hours,
    and refreshes it safely without interrupting active searches.
    """
    global _bg_refresh_thread, _bg_refresh_stop_event
    if _bg_refresh_thread and _bg_refresh_thread.is_alive():
        return

    _bg_refresh_stop_event = threading.Event()

    def _worker_loop():
        logger.info(f"Periodic source refresh worker started (check interval={interval_seconds}s)")
        # Warmup initial check (default 5s, or shorter if test interval is smaller)
        actual_warmup = warmup_seconds if warmup_seconds is not None else min(interval_seconds, 5)
        for _ in range(actual_warmup):
            if _bg_refresh_stop_event and _bg_refresh_stop_event.is_set():
                return
            time.sleep(1)
        try:
            sm = source_manager if source_manager is not None else SourceManager()
            refreshed = sm.check_and_refresh_expired()
            if refreshed:
                logger.info(f"Startup check refreshed {len(refreshed)} expired sources: {list(refreshed.keys())}")
        except Exception as ex:
            logger.warning(f"Startup source refresh check error: {ex}")

        while _bg_refresh_stop_event and not _bg_refresh_stop_event.is_set():
            # Wait for interval_seconds, checking stop_event every second
            for _ in range(max(1, interval_seconds)):
                if _bg_refresh_stop_event and _bg_refresh_stop_event.is_set():
                    return
                time.sleep(1)
            try:
                sm = source_manager if source_manager is not None else SourceManager()
                refreshed = sm.check_and_refresh_expired()
                if refreshed:
                    logger.info(f"Periodic worker refreshed {len(refreshed)} expired sources: {list(refreshed.keys())}")
            except Exception as ex:
                logger.warning(f"Periodic source refresh check error: {ex}")

    _bg_refresh_thread = threading.Thread(
        target=_worker_loop, daemon=True, name="PeriodicSourceRefreshWorker"
    )
    _bg_refresh_thread.start()


def stop_periodic_source_refresh_worker() -> None:
    """Stop the background source refresh worker thread cleanly."""
    global _bg_refresh_stop_event, _bg_refresh_thread
    if _bg_refresh_stop_event:
        _bg_refresh_stop_event.set()
    if _bg_refresh_thread and _bg_refresh_thread.is_alive():
        _bg_refresh_thread.join(timeout=2.0)
    _bg_refresh_thread = None
    _bg_refresh_stop_event = None
