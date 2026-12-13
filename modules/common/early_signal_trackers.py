"""
Early-signal update trackers for UN, OFAC, and UK sanctions lists (Part B3).

These trackers show 'Update due' / 'UN update due' plus a link and change text.
They NEVER edit local screening data.
"""

from datetime import datetime
import hashlib
import json
import logging
import re
from typing import Any, Callable, Dict, List, Optional
import urllib.parse

logger = logging.getLogger(__name__)

UN_PRESS_URL = "https://main.un.org/securitycouncil/en/content/press-releases-0"
OFAC_RECENT_ACTIONS_URL = "https://ofac.treasury.gov/recent-actions"
OFAC_HASHES_URL = "https://ofac.treasury.gov/specially-designated-nationals-list-data-formats-data-schemas"
UK_CONTENT_API_URL = "https://www.gov.uk/api/content/government/publications/the-uk-sanctions-list"
UK_PAGE_URL = "https://www.gov.uk/government/publications/the-uk-sanctions-list"


def _parse_iso_date(raw: str) -> str:
    s = re.sub(r"\s+", " ", (raw or "").strip())
    if not s or s == "Not stated by publisher":
        return ""
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    s_clean = s.replace(",", "")
    for fmt in ("%d-%b-%Y", "%d %b %Y", "%d %B %Y", "%B %d %Y", "%b %d %Y", "%m/%d/%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s_clean, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<script[^>]*>.*?</script>", " ", raw or "", flags=re.I | re.S)
    txt = re.sub(r"<style[^>]*>.*?</style>", " ", txt, flags=re.I | re.S)
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


def check_un_early_signal(
    un_copy_date: str,
    fetcher: Optional[Callable[[str], str]] = None,
    url: str = UN_PRESS_URL,
) -> Dict[str, Any]:
    """Read Security Council press-release pages (SC/xxxxx) and compare against UN list dateGenerated."""
    from modules.common.http_client import safe_http_get

    copy_iso = _parse_iso_date(un_copy_date)
    try:
        if fetcher is not None:
            html = fetcher(url)
        else:
            resp = safe_http_get(url, allowed_domains=["un.org"], timeout=15)
            html = resp.text
    except Exception as exc:
        return {
            "source": "un_csl",
            "status": "NOT_COMPLETED",
            "update_due": False,
            "message": f"UN early-signal check not completed ({exc})",
            "ref_numbers": [],
            "link": url,
            "change_text": "",
        }

    entries: List[Dict[str, str]] = []
    # Match anchors or blocks containing SC/xxxxx and a date
    for m in re.finditer(
        r'<a[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>((?:(?!<a\b).){0,250})',
        html or "",
        re.I | re.S,
    ):
        href, title_raw, trailing = m.group(1), m.group(2), m.group(3)
        title = _strip_html(title_raw)
        combined = f"{title} {_strip_html(trailing)}"
        sc_m = re.search(r"\b(SC/\d{4,6})\b", combined, re.I)
        if not sc_m:
            continue
        date_m = re.search(
            r"(\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Za-z]{3,9}\s+202\d|[A-Za-z]{3,9}\s+\d{1,2},?\s+202\d)",
            combined,
        )
        d_iso = _parse_iso_date(date_m.group(1)) if date_m else ""
        if d_iso:
            entries.append({
                "ref": sc_m.group(1).upper(),
                "date": d_iso,
                "title": title,
                "link": urllib.parse.urljoin(url, href),
            })

    if not entries:
        return {
            "source": "un_csl",
            "status": "NOT_COMPLETED",
            "update_due": False,
            "message": "UN early-signal check not completed (no SC press releases parsed)",
            "ref_numbers": [],
            "link": url,
            "change_text": "",
        }

    newer = [e for e in entries if copy_iso and e["date"] > copy_iso]
    if newer:
        newest = max(newer, key=lambda e: e["date"])
        refs = [e["ref"] for e in newer]
        return {
            "source": "un_csl",
            "status": "UPDATE_DUE",
            "update_due": True,
            "message": f"UN update due ({', '.join(refs)}): {newest['title']}",
            "ref_numbers": refs,
            "link": newest["link"],
            "change_text": newest["title"],
            "latest_date": newest["date"],
        }

    latest = max(entries, key=lambda e: e["date"])
    return {
        "source": "un_csl",
        "status": "OK",
        "update_due": False,
        "message": f"UN list up to date (latest release {latest['ref']} dated {latest['date']})",
        "ref_numbers": [latest["ref"]],
        "link": latest["link"],
        "change_text": latest["title"],
        "latest_date": latest["date"],
    }


def check_ofac_early_signal(
    ofac_copy_date: str,
    fetcher: Optional[Callable[[str], str]] = None,
    url: str = OFAC_RECENT_ACTIONS_URL,
) -> Dict[str, Any]:
    """Read OFAC Recent Actions page for 'Sanctions List Updates' newer than our SDN copy."""
    from modules.common.http_client import safe_http_get

    copy_iso = _parse_iso_date(ofac_copy_date)
    try:
        if fetcher is not None:
            html = fetcher(url)
        else:
            resp = safe_http_get(url, allowed_domains=["treasury.gov", "ofac.treasury.gov"], timeout=15)
            html = resp.text
    except Exception as exc:
        return {
            "source": "us_ofac",
            "status": "NOT_COMPLETED",
            "update_due": False,
            "message": f"OFAC early-signal check not completed ({exc})",
            "link": url,
            "change_text": "",
        }

    entries: List[Dict[str, str]] = []
    for m in re.finditer(
        r'((?:(?!</a>).){0,200})<a[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>((?:(?!<a\b).){0,250})',
        html or "",
        re.I | re.S,
    ):
        before, href, title_raw, after = m.group(1), m.group(2), m.group(3), m.group(4)
        title = _strip_html(title_raw)
        combined = f"{_strip_html(before)} {title} {_strip_html(after)}"
        if "sanctions list update" not in combined.lower() and "sdn" not in combined.lower():
            continue
        date_m = re.search(
            r"(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/202\d|[A-Za-z]{3,9}\s+\d{1,2},?\s+202\d|\d{1,2}\s+[A-Za-z]{3,9}\s+202\d)",
            combined,
        )
        d_iso = _parse_iso_date(date_m.group(1)) if date_m else ""
        if d_iso:
            entries.append({
                "date": d_iso,
                "title": title,
                "link": urllib.parse.urljoin(url, href),
            })

    if not entries:
        return {
            "source": "us_ofac",
            "status": "NOT_COMPLETED",
            "update_due": False,
            "message": "OFAC early-signal check not completed (no Sanctions List Updates parsed)",
            "link": url,
            "change_text": "",
        }

    newest = max(entries, key=lambda e: e["date"])
    if copy_iso and newest["date"] > copy_iso:
        return {
            "source": "us_ofac",
            "status": "UPDATE_DUE",
            "update_due": True,
            "message": f"Update due ({newest['date']}): {newest['title']}",
            "link": newest["link"],
            "change_text": newest["title"],
            "latest_date": newest["date"],
        }

    return {
        "source": "us_ofac",
        "status": "OK",
        "update_due": False,
        "message": f"OFAC SDN up to date (latest update {newest['date']})",
        "link": newest["link"],
        "change_text": newest["title"],
        "latest_date": newest["date"],
    }


def parse_ofac_published_sha256(hash_page_text: str, filename: str = "sdn.csv") -> str:
    """Extract the 64-char hex SHA-256 for a given OFAC filename from OFAC's hash page/manifest."""
    text = hash_page_text or ""
    # Try filename-associated hash first
    m = re.search(
        rf"{re.escape(filename)}.{{0,150}}?\b([0-9a-fA-F]{{64}})\b",
        text,
        re.I | re.S,
    )
    if m:
        return m.group(1).lower()
    m_plain = re.match(r"^\s*([0-9a-fA-F]{64})\b", text)
    if m_plain:
        return m_plain.group(1).lower()
    return ""


def verify_ofac_file_sha256(file_bytes: bytes, expected_sha256: str, filename: str = "sdn.csv") -> str:
    """Verify downloaded OFAC file bytes against OFAC's published SHA-256; reject mismatch."""
    expected = (expected_sha256 or "").strip().lower()
    if not re.match(r"^[0-9a-f]{64}$", expected):
        raise ValueError(f"Invalid or missing expected OFAC SHA-256 for {filename}: {expected_sha256!r}")
    actual = hashlib.sha256(file_bytes).hexdigest().lower()
    if actual != expected:
        raise ValueError(
            f"OFAC SHA-256 mismatch for {filename}: expected {expected}, got {actual}"
        )
    return actual


def check_uk_early_signal(
    uk_report_date: str,
    fetcher: Optional[Callable[[str], str]] = None,
    url: str = UK_CONTENT_API_URL,
) -> Dict[str, Any]:
    """Read 'UK Sanctions List' GOV.UK Content API and compare against CSV Report Date."""
    from modules.common.http_client import safe_http_get

    copy_iso = _parse_iso_date(uk_report_date)
    try:
        if fetcher is not None:
            raw_json = fetcher(url)
        else:
            resp = safe_http_get(url, allowed_domains=["gov.uk"], timeout=15)
            raw_json = resp.text
        payload = json.loads(raw_json)
        if not isinstance(payload, dict):
            raise ValueError("Expected JSON object")
    except Exception as exc:
        return {
            "source": "uk_csl",
            "status": "NOT_COMPLETED",
            "update_due": False,
            "message": f"UK early-signal check not completed ({exc})",
            "link": UK_PAGE_URL,
            "change_text": "",
        }

    updated_raw = payload.get("public_updated_at") or payload.get("updated_at") or ""
    api_iso = _parse_iso_date(str(updated_raw))
    if not api_iso:
        return {
            "source": "uk_csl",
            "status": "NOT_COMPLETED",
            "update_due": False,
            "message": "UK early-signal check not completed (last updated date missing)",
            "link": UK_PAGE_URL,
            "change_text": "",
        }

    details = payload.get("details") or {}
    history = details.get("change_history") or []
    change_note = ""
    if isinstance(history, list) and history:
        change_note = str(history[0].get("note") or "").strip()
    if not change_note:
        change_note = str(details.get("change_note") or payload.get("description") or "").strip()

    if copy_iso and api_iso > copy_iso:
        return {
            "source": "uk_csl",
            "status": "UPDATE_DUE",
            "update_due": True,
            "message": f"Update due ({api_iso}): {change_note or 'UK Sanctions List updated'}",
            "link": UK_PAGE_URL,
            "change_text": change_note,
            "latest_date": api_iso,
        }

    return {
        "source": "uk_csl",
        "status": "OK",
        "update_due": False,
        "message": f"UK Sanctions List up to date ({api_iso})",
        "link": UK_PAGE_URL,
        "change_text": change_note,
        "latest_date": api_iso,
    }
