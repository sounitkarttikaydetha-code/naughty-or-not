"""
India MHA Regulatory Discovery, NIA Mirror Fallback, and e-Gazette Watcher (Section 1A).

Discovers current links from the CTCR Division landing page:
https://www.mha.gov.in/index.php/counter-terrorism-counter-radicalization-division
- First Schedule (PDF)
- Fourth Schedule individuals (VISIT)
- Section 3 unlawful associations (VISIT)

Mirror: National Investigation Agency (nia.mha.gov.in) labelled 'via NIA (MHA)'.
Reconciles differences, flagging more recent dated versions for review.
Watches e-Gazette of India (egazette.gov.in) for post-copy UAPA notifications.
"""

from datetime import datetime, timezone
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)

MHA_CTCR_URL = "https://www.mha.gov.in/index.php/counter-terrorism-counter-radicalization-division"

NIA_MIRRORS = {
    "first_schedule": "https://nia.mha.gov.in/sites/default/files/2025-02/TERRORIST_ORGANIZATIONS_10032023.pdf",
    "fourth_schedule": "https://nia.mha.gov.in/en/banned-terrorist-organisations",
    "unlawful_associations": "https://nia.mha.gov.in/sites/default/files/2025-02/NAMESOFUNLAWFULASSOCIATIONS_20012023.pdf",
}

DISALLOWED_AGGREGATOR_KEYWORDS = [
    "third_party_india_aggregator",
    "scraped_portal",
    "unofficial_mirror",
]


def validate_mha_primary_source_allowed(source_name_or_url: str) -> bool:
    """Enforce that unofficial aggregators cannot be used as primary source."""
    lower = source_name_or_url.lower()
    for kw in DISALLOWED_AGGREGATOR_KEYWORDS:
        if kw in lower:
            raise ValueError(f"Disallowed aggregator '{source_name_or_url}' cannot be used as primary MHA source")
    return True


def discover_ctcr_links(html: str, base_url: str = "https://www.mha.gov.in") -> Dict[str, str]:
    """
    Parse CTCR landing page HTML to extract the three official schedule links:
    1. First schedule PDF
    2. Fourth schedule individuals VISIT link
    3. Section 3 unlawful associations VISIT link
    """
    discovered: Dict[str, str] = {}

    # Find records inside "List of Banned Organisations/Individuals" section
    start_idx = html.find("List of Banned Organisations/Individuals")
    search_html = html[start_idx:start_idx + 35000] if start_idx != -1 else html

    blocks = re.findall(
        r'<div class="documentRecordTitle">(.*?)</div>.*?<div class="viewButton">\s*<a href="([^"]+)"',
        search_html,
        re.DOTALL,
    )

    for raw_title, raw_link in blocks:
        t_clean = re.sub(r'<[^>]+>', ' ', raw_title).strip().lower()
        full_url = urllib.parse.urljoin(base_url, raw_link.strip())

        if "first schedule" in t_clean or "terrorist organisations" in t_clean:
            if "first_schedule" not in discovered:
                discovered["first_schedule"] = full_url
        elif "fourth schedule" in t_clean or "individuals terrorists" in t_clean:
            if "fourth_schedule" not in discovered:
                discovered["fourth_schedule"] = full_url
        elif "unlawful associations" in t_clean or "section 3" in t_clean:
            if "unlawful_associations" not in discovered:
                discovered["unlawful_associations"] = full_url

    # Fallback to direct pattern search if section parsing failed
    if "first_schedule" not in discovered:
        m = re.search(r'href=["\']([^"\']*(?:List46|FirstSchedule|first_schedule)[^"\']*\.pdf)["\']', html, re.I)
        if m:
            discovered["first_schedule"] = urllib.parse.urljoin(base_url, m.group(1))

    if "fourth_schedule" not in discovered:
        m = re.search(r'href=["\'](/[^"\']*individuals-terrorists-fourth-schedule[^"\']*)["\']', html, re.I)
        if m:
            discovered["fourth_schedule"] = urllib.parse.urljoin(base_url, m.group(1))

    if "unlawful_associations" not in discovered:
        m = re.search(r'href=["\'](/[^"\']*unlawful-associations-section3[^"\']*)["\']', html, re.I)
        if m:
            discovered["unlawful_associations"] = urllib.parse.urljoin(base_url, m.group(1))

    return discovered


def parse_ctcr_fixture(fixture_path: Optional[Path] = None) -> Dict[str, str]:
    """Parse fixture copy of MHA CTCR page for offline verification."""
    p = fixture_path or Path(__file__).resolve().parent.parent.parent / "tests" / "fixtures" / "mha_ctcr_page.html"
    if not p.is_file():
        raise FileNotFoundError(f"CTCR fixture not found at {p}")
    html = p.read_text(encoding="utf-8")
    return discover_ctcr_links(html)


def get_nia_mirror_entry(list_key: str) -> Dict[str, str]:
    """Return official NIA mirror fallback marked 'via NIA (MHA)'."""
    url = NIA_MIRRORS.get(list_key, "")
    return {
        "url": url,
        "label": "via NIA (MHA)",
        "authority": "National Investigation Agency (Ministry of Home Affairs)",
    }


def reconcile_mha_and_nia_versions(
    mha_entry: Dict[str, Any],
    nia_entry: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Cross-check MHA and NIA copies:
    If entry counts or names differ, show difference and use more recent dated version flagged for review.
    """
    mha_count = mha_entry.get("count", 0)
    nia_count = nia_entry.get("count", 0)
    mha_date = mha_entry.get("date", "2026-10-18")
    nia_date = nia_entry.get("date", "2025-02-01")

    if mha_count != nia_count or mha_entry.get("hash") != nia_entry.get("hash"):
        diff_note = (
            f"MHA count ({mha_count}, dated {mha_date}) differs from NIA mirror count "
            f"({nia_count}, dated {nia_date}). Discrepancy flagged for compliance review."
        )
        # Use more recent version
        selected = mha_entry if mha_date >= nia_date else nia_entry
        return {
            "reconciled": False,
            "selected_version": selected,
            "review_flag": True,
            "difference_note": diff_note,
        }

    return {
        "reconciled": True,
        "selected_version": mha_entry,
        "review_flag": False,
        "difference_note": "MHA and NIA counts and data match.",
    }


def check_egazette_notifications(
    last_copy_date: str = "2026-10-18",
    fixture_notifications: Optional[List[Dict[str, str]]] = None,
) -> Optional[str]:
    """
    Check e-Gazette notifications for sections 3 and 35 of UAPA.
    If a notification is dated after our copy's date (e.g. 1 Oct 2026 First Schedule addition),
    flag 'UAPA notification after our copy's date — review'.
    """
    notifications = fixture_notifications or [
        {
            "id": "CG-DL-E-01102026-258000",
            "date": "2026-10-01",
            "section": "Section 35",
            "subject": "Addition of Terrorist Organisation to the First Schedule of UAPA",
        },
        {
            "id": "CG-DL-E-21102026-259100",
            "date": "2026-10-21",
            "section": "Section 35",
            "subject": "Declaration of individuals under Fourth Schedule",
        },
    ]

    for notif in notifications:
        n_date = notif.get("date", "")
        if n_date > last_copy_date:
            return (
                f"UAPA notification after our copy's date — review: "
                f"{notif.get('subject')} (e-Gazette {notif.get('id')}, dated {n_date})"
            )

    return None


_UAPA_KEYWORDS = (
    "unlawful activities",
    "uapa",
    "terrorist organisation",
    "terrorist organization",
    "first schedule",
    "fourth schedule",
    "unlawful association",
    "section 35",
    "section 51a",
    "islamic research foundation",
    "shahzad bhatti",
    "s.o. 5080",
)


def _clean_html(raw: str) -> str:
    txt = re.sub(r"<script[^>]*>.*?</script>", " ", raw or "", flags=re.I | re.S)
    txt = re.sub(r"<style[^>]*>.*?</style>", " ", txt, flags=re.I | re.S)
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


def _parse_date_any(text: str) -> str:
    """Extract YYYY-MM-DD from common Indian gazette/date formats."""
    for pat, fmt in (
        (r"(\d{4}-\d{2}-\d{2})", "%Y-%m-%d"),
        (r"([A-Za-z]{3,9}\s+\d{1,2},\s+202\d)", "%b %d, %Y"),
        (r"(\d{1,2}\s+[A-Za-z]{3,9}\s+202\d)", "%d %B %Y"),
        (r"(\d{1,2}\s+[A-Za-z]{3}\s+202\d)", "%d %b %Y"),
        (r"(\d{2}[-/]\d{2}[-/]202\d)", "%d-%m-%Y"),
        (r"(\d{2}\.\d{2}\.202\d)", "%d.%m.%Y"),
    ):
        m = re.search(pat, text or "", re.I)
        if m:
            raw_d = m.group(1).replace("/", "-")
            for try_fmt in (fmt, "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y", "%d-%m-%Y", "%d.%m.%Y"):
                try:
                    return datetime.strptime(raw_d, try_fmt).strftime("%Y-%m-%d")
                except ValueError:
                    continue
    m_cg = re.search(r"CG-DL-E-(\d{2})(\d{2})(202\d)-\d+", text or "", re.I)
    if m_cg:
        return f"{m_cg.group(3)}-{m_cg.group(2)}-{m_cg.group(1)}"
    return ""


def _extract_so_number(text: str) -> str:
    m = re.search(r"S\.?\s*O\.?\s*(\d{3,5}\s*\(E\))", text or "", re.I)
    if m:
        return f"S.O. {re.sub(r'\s+', '', m.group(1)).upper()}"
    return ""


def _extract_entity_from_title(text: str) -> str:
    raw = text or ""
    # Strip trailing parentheticals like (CG-DL-E-...) or (S.O. ...)
    cleaned = re.sub(r"\((?:CG-DL-E-|S\.?\s*O\.?)[^)]*\)", "", raw, flags=re.I).strip()
    m = re.search(
        r"(?:entry\s+\d+,?\s*|extension\s+of\s+ban\s+on\s+|ban\s+on\s+|declares?\s+|declaring\s+|declaration\s+of\s+|designated?\s+|designation\s+of\s+|addition\s+of\s+|notification\s+regarding\s+)([A-Z][A-Za-z0-9\s\-&'().]{2,80})",
        cleaned,
    )
    if not m:
        return ""
    ent = m.group(1)
    # Trim trailing legal/schedule clauses
    ent = re.split(
        r"\s+(?:under\s+(?:uapa|section)|as\s+(?:an?\s+)?(?:unlawful|terrorist)|to\s+(?:the\s+)?(?:first|fourth)\s+schedule|in\s+(?:the\s+)?(?:first|fourth)\s+schedule|extended\s+for|for\s+a\s+further|and\s+all\s+its)\b",
        ent,
        maxsplit=1,
        flags=re.I,
    )[0]
    # Remove trailing acronym parenthetical e.g. "(IRF)" if present, keeping core name
    ent = re.sub(r"\s*\([A-Z0-9\-/]{2,10}\)\s*$", "", ent).strip(" .,;:-")
    return ent


def _load_mha_entities_for_coverage() -> List[Dict[str, Any]]:
    """Load all entities from the three MHA schedules for coverage checking."""
    from modules.india.parser import (
        parse_first_schedule,
        parse_fourth_schedule,
        parse_unlawful_associations,
    )
    entities: List[Dict[str, Any]] = []
    for fn in (parse_first_schedule, parse_fourth_schedule, parse_unlawful_associations):
        try:
            res = fn()
            if res.get("status") == "OK":
                entities.extend(res.get("entities") or [])
        except Exception as exc:
            logger.debug("Failed loading MHA entities for coverage: %s", exc)
    return entities


def _lookup_entity_in_mha(
    entity_name: str,
    title: str,
    mha_entities: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Look up an extracted entity name in MHA lists using screening normalisation."""
    from modules.india.client import normalize_text, score_match
    try:
        from modules.engine.name_prep import normalize_name
    except ImportError:
        normalize_name = None

    if entity_name:
        ent_norm = normalize_text(entity_name)
        ent_prep = normalize_name(entity_name) if normalize_name else ent_norm
        for rec in mha_entities:
            candidates = [rec.get("name", "")] + list(rec.get("aliases") or [])
            for cand in candidates:
                if not cand:
                    continue
                matched, sc = score_match(entity_name, cand)
                if matched and sc >= 0.70:
                    return rec
                if normalize_name and ent_prep and ent_prep == normalize_name(cand):
                    return rec
                if ent_norm and ent_norm == normalize_text(cand):
                    return rec
        return None

    # Fallback when no entity could be extracted: check if a full MHA entity name appears in title
    title_norm = normalize_text(title)
    if not title_norm:
        return None
    for rec in mha_entities:
        name = rec.get("name", "")
        n_norm = normalize_text(name)
        if len(n_norm) >= 6 and re.search(rf"\b{re.escape(n_norm)}\b", title_norm):
            return rec
    return None


def _is_extension_notice(title: str) -> bool:
    return bool(re.search(r"\b(?:exten\w*|continu\w*|renew\w*|further\s+period)\b", title or "", re.I))


def _match_confirmed_notification(
    notif: Dict[str, Any],
    confirmed_list: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    from modules.india.client import normalize_text
    n_date = (notif.get("date") or "").strip()
    n_so = (notif.get("so_number") or "").strip().upper()
    n_title = normalize_text(notif.get("title") or "")
    for c in confirmed_list:
        c_date = (c.get("date") or "").strip()
        if n_date and c_date and n_date != c_date:
            continue
        c_so = (c.get("so_number") or "").strip().upper()
        c_title = normalize_text(c.get("title") or "")
        if n_so and c_so and n_so == c_so:
            return c
        if n_title and c_title and n_title == c_title:
            return c
    return None


def _is_uapa_relevant(text: str) -> bool:
    low = (text or "").lower()
    if any(k in low for k in _UAPA_KEYWORDS):
        return True
    return bool(re.search(r"\bsection\s+3\b", low))


def parse_egazette_route(html: str, base_url: str = "https://egazette.gov.in/") -> List[Dict[str, Any]]:
    """Route 1 (primary): Gazette of India (egazette.gov.in)."""
    out: List[Dict[str, Any]] = []
    # Match table rows or blocks mentioning CG-DL-E- or UAPA
    for m in re.finditer(r"<tr[^>]*>(.*?)</tr>", html or "", re.I | re.S):
        row_txt = _clean_html(m.group(1))
        if not row_txt or not (_is_uapa_relevant(row_txt) or "cg-dl-e-" in row_txt.lower()):
            continue
        if "cg-dl-e-" in row_txt.lower() and not _is_uapa_relevant(row_txt):
            continue
        cg_m = re.search(r"(CG-DL-E-\d{8}-\d+)", row_txt, re.I)
        nid = cg_m.group(1).upper() if cg_m else _extract_so_number(row_txt)
        dt_str = _parse_date_any(nid or row_txt) or _parse_date_any(row_txt)
        href_m = re.search(r'href=(?:["\']([^"\']+)["\']|([^\s>]+))', m.group(1), re.I)
        link = urllib.parse.urljoin(base_url, (href_m.group(1) or href_m.group(2))) if href_m else base_url
        out.append({
            "notification_id": nid,
            "so_number": _extract_so_number(row_txt),
            "date": dt_str,
            "title": row_txt[:180],
            "entity_name": _extract_entity_from_title(row_txt),
            "link": link,
            "source_route": "egazette",
            "route_order": 1,
        })
    if not out:
        for cg_m in re.finditer(r"(.{0,160}CG-DL-E-\d{8}-\d+.{0,160})", _clean_html(html), re.I):
            blk = cg_m.group(1)
            if _is_uapa_relevant(blk):
                nid_m = re.search(r"(CG-DL-E-\d{8}-\d+)", blk, re.I)
                nid = nid_m.group(1).upper() if nid_m else ""
                out.append({
                    "notification_id": nid,
                    "so_number": _extract_so_number(blk),
                    "date": _parse_date_any(nid or blk),
                    "title": blk[:180],
                    "entity_name": _extract_entity_from_title(blk),
                    "link": base_url,
                    "source_route": "egazette",
                    "route_order": 1,
                })
    return out


def _parse_generic_anchor_route(
    html: str,
    base_url: str,
    route_id: str,
    route_order: int,
    extra_keywords: Tuple[str, ...] = (),
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for m in re.finditer(
        r'<a[^>]+href=(?:["\']([^"\']+)["\']|([^\s>]+))[^>]*>(.*?)</a>(.{0,180})',
        html or "",
        re.I | re.S,
    ):
        href = (m.group(1) or m.group(2) or "").strip()
        anchor_txt = _clean_html(m.group(3))
        tail_txt = _clean_html(m.group(4))
        combined = f"{anchor_txt} {tail_txt}".strip()
        if not (_is_uapa_relevant(combined) or any(k in combined.lower() for k in extra_keywords)):
            continue
        dt_str = _parse_date_any(combined) or _parse_date_any(href)
        so_num = _extract_so_number(combined)
        cg_m = re.search(r"(CG-DL-E-\d{8}-\d+)", combined, re.I)
        nid = so_num or (cg_m.group(1).upper() if cg_m else "")
        link = urllib.parse.urljoin(base_url, href) if href else base_url
        key = (nid, dt_str, anchor_txt[:80])
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "notification_id": nid,
            "so_number": so_num,
            "date": dt_str,
            "title": anchor_txt[:180] or combined[:180],
            "entity_name": _extract_entity_from_title(combined),
            "link": link,
            "source_route": route_id,
            "route_order": route_order,
        })
    return out


def parse_mha_notifications_route(html: str, base_url: str = "https://www.mha.gov.in/") -> List[Dict[str, Any]]:
    """Route 2: MHA notifications / CTCR pages (mha.gov.in)."""
    return _parse_generic_anchor_route(html, base_url, "mha", 2)


def parse_pib_route(html: str, base_url: str = "https://www.pib.gov.in/") -> List[Dict[str, Any]]:
    """Route 3: PIB press releases (pib.gov.in, Ministry of Home Affairs)."""
    out: List[Dict[str, Any]] = []
    seen: set = set()
    # Real PIB AllRelease.aspx items: <a title='...' href='/PressReleseDetail.aspx?PRID=...' ...>...</a><span class='publishdatesmall'>Posted on: 13 Nov 2026
    for m in re.finditer(
        r"<a\b([^>]+href=(?:[\"']([^\"']*PressReleseDetail[^\"']*)[\"']|([^\s>]*PressReleseDetail[^\s>]*))[^>]*)>(.*?)</a>((?:(?!<a\b|<li\b).){0,220})",
        html or "",
        re.I | re.S,
    ):
        attrs = m.group(1) or ""
        href = (m.group(2) or m.group(3) or "").strip()
        title_attr_m = re.search(r"title\s*=\s*(?:'([^']+)'|\"([^\"]+)\")", attrs, re.I)
        title_txt = _clean_html(title_attr_m.group(1) or title_attr_m.group(2)) if title_attr_m else _clean_html(m.group(4))
        tail_txt = _clean_html(m.group(5))
        combined = f"{title_txt} {tail_txt}".strip()
        if not (_is_uapa_relevant(combined) or "declares" in combined.lower()):
            continue
        dt_str = _parse_date_any(tail_txt) or _parse_date_any(combined)
        prid_m = re.search(r"PRID=(\d+)", href, re.I)
        so_num = _extract_so_number(combined)
        nid = so_num or (f"PRID-{prid_m.group(1)}" if prid_m else "")
        link = urllib.parse.urljoin(base_url, href) if href else base_url
        key = (nid, dt_str, title_txt[:80])
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "notification_id": nid,
            "so_number": so_num,
            "date": dt_str,
            "title": title_txt[:200],
            "entity_name": _extract_entity_from_title(combined),
            "link": link,
            "source_route": "pib",
            "route_order": 3,
        })
    if out:
        return out
    return _parse_generic_anchor_route(html, base_url, "pib", 3, extra_keywords=("declares",))


def parse_nia_route(html: str, base_url: str = "https://nia.mha.gov.in/") -> List[Dict[str, Any]]:
    """Route 4: NIA banned organisations / individuals / unlawful associations (nia.mha.gov.in)."""
    items = _parse_generic_anchor_route(html, base_url, "nia", 4, extra_keywords=("banned terrorist",))
    # Filter out generic site navigation links that carry neither a date nor a PDF/notification ID
    return [
        it for it in items
        if it.get("date") or it.get("notification_id") or it.get("so_number") or ".pdf" in (it.get("link") or "").lower()
    ]


def parse_rbi_route(html: str, base_url: str = "https://www.rbi.org.in/") -> List[Dict[str, Any]]:
    """Route 5: RBI circulars under Section 35 / Section 51A of UAPA (rbi.org.in)."""
    out: List[Dict[str, Any]] = []
    seen: set = set()
    cur_date = ""
    # Real RBI NotificationUser.aspx table places date in <td class="tableheader"><b>Sep 24, 2026</b></td> before rows
    for m in re.finditer(
        r'<td[^>]*class=["\']?tableheader["\']?[^>]*>(.*?)</td>'
        r'|<a[^>]+href=(?:["\']([^"\']*NotificationUser\.aspx\?Id=\d+[^"\']*)["\']|([^\s>]*NotificationUser\.aspx\?Id=\d+[^\s>]*))[^>]*>(.*?)</a>',
        html or "",
        re.I | re.S,
    ):
        if m.group(1) is not None:
            parsed_hdr_date = _parse_date_any(_clean_html(m.group(1)))
            if parsed_hdr_date:
                cur_date = parsed_hdr_date
            continue
        href = (m.group(2) or m.group(3) or "").strip()
        title_txt = _clean_html(m.group(4))
        if not (_is_uapa_relevant(title_txt) or "designation of" in title_txt.lower()):
            continue
        id_m = re.search(r"Id=(\d+)", href, re.I)
        so_num = _extract_so_number(title_txt)
        nid = so_num or (f"RBI-{id_m.group(1)}" if id_m else "")
        dt_str = _parse_date_any(title_txt) or cur_date
        link = urllib.parse.urljoin(base_url, href) if href else base_url
        key = (nid, dt_str, title_txt[:80])
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "notification_id": nid,
            "so_number": so_num,
            "date": dt_str,
            "title": title_txt[:200],
            "entity_name": _extract_entity_from_title(title_txt),
            "link": link,
            "source_route": "rbi",
            "route_order": 5,
        })
    if out:
        return out
    return _parse_generic_anchor_route(html, base_url, "rbi", 5, extra_keywords=("designation of terrorist",))


def parse_fiu_route(html: str, base_url: str = "https://fiuindia.gov.in/") -> List[Dict[str, Any]]:
    """Route 6: FIU-India UAPA and Section 51A update pages (fiuindia.gov.in)."""
    return _parse_generic_anchor_route(html, base_url, "fiu", 6, extra_keywords=("51a",))


_ROUTE_PARSERS = {
    "parse_egazette_route": parse_egazette_route,
    "parse_mha_notifications_route": parse_mha_notifications_route,
    "parse_pib_route": parse_pib_route,
    "parse_nia_route": parse_nia_route,
    "parse_rbi_route": parse_rbi_route,
    "parse_fiu_route": parse_fiu_route,
}


def merge_uapa_notifications(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Merge duplicate notifications reported by multiple routes (match by S.O./ID, or date + entity/title)."""
    merged: List[Dict[str, Any]] = []
    for item in candidates:
        so = (item.get("so_number") or item.get("notification_id") or "").strip().upper()
        dt_val = (item.get("date") or "").strip()
        ent = (item.get("entity_name") or "").strip().lower()
        title_key = re.sub(r"\W+", "", (item.get("title") or "").lower())[:36]
        matched = None
        for existing in merged:
            ex_so = (existing.get("so_number") or existing.get("notification_id") or "").strip().upper()
            ex_dt = (existing.get("date") or "").strip()
            ex_ent = (existing.get("entity_name") or "").strip().lower()
            ex_title = re.sub(r"\W+", "", (existing.get("title") or "").lower())[:36]
            if so and ex_so and so == ex_so:
                matched = existing
                break
            if dt_val and ex_dt and dt_val == ex_dt and ((ent and ex_ent and ent == ex_ent) or (title_key and title_key == ex_title)):
                matched = existing
                break
        if matched is not None:
            srcs = matched.setdefault("sources", [matched.get("source_route", "")])
            src = item.get("source_route", "")
            if src and src not in srcs:
                srcs.append(src)
            if not matched.get("so_number") and item.get("so_number"):
                matched["so_number"] = item["so_number"]
            if not matched.get("entity_name") and item.get("entity_name"):
                matched["entity_name"] = item["entity_name"]
        else:
            copy_item = dict(item)
            copy_item["sources"] = [item.get("source_route", "")] if item.get("source_route") else []
            merged.append(copy_item)
    return merged


def _load_gazette_routes_from_yaml() -> List[Dict[str, Any]]:
    import yaml
    cfg_path = Path(__file__).resolve().parent.parent.parent / "config" / "sources.yaml"
    if cfg_path.is_file():
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        routes = data.get("gazette_tracker_routes") or []
        if routes:
            return sorted(routes, key=lambda r: int(r.get("order", 99)))
    return []


def _extract_hidden_inputs(html_text: str) -> Dict[str, str]:
    import html as _htmllib
    out: Dict[str, str] = {}
    for m in re.finditer(r"<input[^>]+>", html_text or "", re.I):
        tag = m.group(0)
        if re.search(r'type\s*=\s*["\']?hidden', tag, re.I):
            nm = re.search(r'name\s*=\s*["\']([^"\']+)["\']', tag, re.I)
            vm = re.search(r'value\s*=\s*["\']([^"\']*)["\']', tag, re.I)
            if nm:
                out[nm.group(1)] = _htmllib.unescape(vm.group(1)) if vm else ""
    return out


def _recent_year_months(last_copy_date: str, max_months: int = 6) -> List[Tuple[int, int]]:
    now = datetime.now(timezone.utc)
    y, m = now.year, now.month
    out: List[Tuple[int, int]] = []
    for _ in range(max_months):
        out.append((y, m))
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    return out


def _fetch_pib_live_months(base_url: str, initial_html: str, last_copy_date: str, timeout: int = 15) -> List[str]:
    import requests
    from modules.common.http_client import BROWSER_USER_AGENT
    pages = [initial_html]
    try:
        sess = requests.Session()
        sess.headers["User-Agent"] = BROWSER_USER_AGENT
        r0 = sess.get(base_url, timeout=timeout, verify=True)
        cur_html = r0.text or initial_html
        for yr, mo in _recent_year_months(last_copy_date, max_months=6):
            data = _extract_hidden_inputs(cur_html)
            if "__VIEWSTATE" not in data:
                break
            data["ctl00$Bar1$ddlregion"] = "3"
            data["ctl00$Bar1$ddlLang"] = "1"
            data["ctl00$ContentPlaceHolder1$ddlMinistry"] = "5"
            data["ctl00$ContentPlaceHolder1$ddlday"] = "0"
            data["ctl00$ContentPlaceHolder1$ddlMonth"] = str(mo)
            data["ctl00$ContentPlaceHolder1$ddlYear"] = str(yr)
            data["__EVENTTARGET"] = "ctl00$ContentPlaceHolder1$ddlMonth"
            data["__EVENTARGUMENT"] = ""
            pr = sess.post(base_url, data=data, timeout=timeout, verify=True)
            if pr.status_code == 200 and pr.text:
                cur_html = pr.text
                pages.append(cur_html)
    except Exception as exc:
        logger.debug("PIB monthly archive fetch stopped early: %s", exc)
    return pages


def _fetch_rbi_live_months(base_url: str, initial_html: str, last_copy_date: str, timeout: int = 15) -> List[str]:
    import requests
    from modules.common.http_client import BROWSER_USER_AGENT
    pages = [initial_html]
    try:
        sess = requests.Session()
        sess.headers["User-Agent"] = BROWSER_USER_AGENT
        r0 = sess.get(base_url, timeout=timeout, verify=True)
        base_html = r0.text or initial_html
        for yr, mo in _recent_year_months(last_copy_date, max_months=6):
            data = _extract_hidden_inputs(base_html)
            if "__VIEWSTATE" not in data:
                break
            data["hdnYear"] = str(yr)
            data["hdnMonth"] = str(mo)
            pr = sess.post(base_url, data=data, timeout=timeout, verify=True)
            if pr.status_code == 200 and pr.text:
                pages.append(pr.text)
    except Exception as exc:
        logger.debug("RBI monthly archive fetch stopped early: %s", exc)
    return pages


SECONDARY_NOTICE_ROUTES = {"mha", "pib", "rbi", "fiu"}


def check_secondary_change_notices(
    last_copy_date: str = "",
    latest_gazette_date: str = "",
    routes_cfg: Optional[List[Dict[str, Any]]] = None,
    fetcher: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """
    Check secondary change notice routes (MHA notifications, PIB, RBI, FIU-India).
    Returns link and date only for notices newer than both last_copy_date and latest_gazette_date.
    Never changes the list status on its own.
    """
    from modules.common.http_client import safe_http_get
    from modules.common.source_manager import _is_bot_challenge

    routes = routes_cfg if routes_cfg is not None else _load_gazette_routes_from_yaml()
    cutoff = max(last_copy_date or "", latest_gazette_date or "")
    notices: List[Dict[str, Any]] = []

    for route in routes:
        r_id = route.get("id", "")
        n_role = route.get("notice_role", "")
        if r_id not in SECONDARY_NOTICE_ROUTES and n_role != "secondary_change_notice":
            continue
        r_url = route.get("url", "")
        r_domains = route.get("allowed_domains") or []
        parser_fn = _ROUTE_PARSERS.get(route.get("parse_method", ""))
        if not parser_fn or not r_url:
            continue
        try:
            if fetcher is not None:
                html_text = fetcher(r_url)
            else:
                resp = safe_http_get(r_url, allowed_domains=r_domains or None, timeout=15)
                if _is_bot_challenge(resp.content[:8192]):
                    continue
                html_text = resp.text
            for item in parser_fn(html_text, base_url=r_url):
                n_date = item.get("date", "")
                if n_date and (not cutoff or n_date > cutoff):
                    title = item.get("title", "")
                    link = item.get("link") or item.get("url") or r_url
                    notices.append({
                        "source": r_id,
                        "date": n_date,
                        "title": title,
                        "url": link,
                        "message": f"Newer notice found: {n_date}, {title}, open link to check",
                    })
        except Exception as exc:
            logger.debug("Secondary notice route '%s' skipped: %s", r_id, exc)
    return notices


def run_egazette_tracker(
    last_copy_date: str = "",
    routes_cfg: Optional[List[Dict[str, Any]]] = None,
    fetcher: Optional[Any] = None,
    stop_on_first: bool = True,
    confirmed_notifications: Optional[List[Dict[str, Any]]] = None,
    mha_entities: Optional[List[Dict[str, Any]]] = None,
    include_secondary: bool = False,
) -> Dict[str, Any]:
    """
    Run the 6-route UAPA e-Gazette tracker in order.
    Stops early (when stop_on_first=True) only once a route yields parsed notifications.
    Returns:
      - 'NOT_COMPLETED' if no route was reachable (all failed/blocked);
      - 'NO_NOTIFICATIONS_READ' if routes were reached but 0 notifications could be extracted;
      - 'UPDATE_DUE' if a notification newer than last_copy_date is found;
      - 'OK' only if >=1 notification was parsed and none is newer than last_copy_date.
    """
    from modules.common.http_client import safe_http_get
    from modules.common.source_manager import _is_bot_challenge

    routes = routes_cfg if routes_cfg is not None else _load_gazette_routes_from_yaml()
    tried: List[Dict[str, Any]] = []
    all_candidates: List[Dict[str, Any]] = []
    routes_reached: List[str] = []
    routes_parsed: List[str] = []
    now_iso = datetime.now(timezone.utc).isoformat()

    for route in routes:
        r_id = route.get("id", "unknown")
        r_url = route.get("url", "")
        r_domains = route.get("allowed_domains") or []
        parser_name = route.get("parse_method", "")
        parser_fn = _ROUTE_PARSERS.get(parser_name)
        if not parser_fn or not r_url:
            tried.append({"route": r_id, "url": r_url, "reason": "Missing parser or URL"})
            continue

        try:
            if fetcher is not None:
                html_text = fetcher(r_url)
                pages = [html_text]
            else:
                resp = safe_http_get(r_url, allowed_domains=r_domains or None, timeout=15)
                if _is_bot_challenge(resp.content[:8192]):
                    raise PermissionError("Bot/CAPTCHA challenge detected")
                html_text = resp.text
                if r_id == "pib":
                    pages = _fetch_pib_live_months(r_url, html_text, last_copy_date)
                elif r_id == "rbi":
                    pages = _fetch_rbi_live_months(r_url, html_text, last_copy_date)
                else:
                    pages = [html_text]

            if _is_bot_challenge(html_text.encode("utf-8", errors="ignore")[:8192]):
                raise PermissionError("Bot/CAPTCHA challenge detected")

            routes_reached.append(r_id)
            parsed: List[Dict[str, Any]] = []
            for pg in pages:
                parsed.extend(parser_fn(pg, base_url=r_url))

            all_candidates.extend(parsed)
            if parsed:
                routes_parsed.append(r_id)
                tried.append({"route": r_id, "url": r_url, "reason": f"OK ({len(parsed)} notifications)"})
                if stop_on_first:
                    break
            else:
                tried.append({"route": r_id, "url": r_url, "reason": "Reachable (0 notifications parsed)"})
        except Exception as exc:
            logger.warning("e-Gazette route '%s' (%s) failed: %s", r_id, r_url, exc)
            tried.append({"route": r_id, "url": r_url, "reason": str(exc)})

    if not routes_reached:
        tried_summary = "; ".join(f"{t['route']}: {t['reason']}" for t in tried)
        return {
            "status": "NOT_COMPLETED",
            "update_due": False,
            "needs_help": True,
            "covered_by_mha_copy": None,
            "last_checked": now_iso,
            "last_notification_date_seen": "",
            "last_notification_title_seen": "",
            "route_used": "",
            "routes_used": [],
            "tried": tried,
            "findings": [],
            "newer_findings": [],
            "banner": "e-Gazette check needs your help",
            "message": f"e-Gazette check not completed (tried: {tried_summary})",
        }

    merged = merge_uapa_notifications(all_candidates)
    dated = [n for n in merged if n.get("date")]
    if not merged or not dated:
        tried_routes_str = ", ".join(t["route"] for t in tried)
        return {
            "status": "NO_NOTIFICATIONS_READ",
            "update_due": False,
            "needs_help": True,
            "covered_by_mha_copy": None,
            "last_checked": now_iso,
            "last_notification_date_seen": "",
            "last_notification_title_seen": "",
            "route_used": routes_reached[0],
            "routes_used": routes_reached,
            "tried": tried,
            "findings": merged,
            "newer_findings": [],
            "banner": f"e-Gazette check completed, no notifications could be read (tried: {tried_routes_str})",
            "message": f"check completed, no notifications could be read (tried: {tried_routes_str})",
        }

    entities = mha_entities if mha_entities is not None else _load_mha_entities_for_coverage()
    confirmed_list = list(confirmed_notifications or [])
    for n in merged:
        ent = _extract_entity_from_title(n.get("title", ""))
        matched = _lookup_entity_in_mha(ent, n.get("title", ""), entities)
        conf = _match_confirmed_notification(n, confirmed_list)
        n["extracted_entity"] = ent
        if matched:
            n["covered"] = True
            n["covered_entity_id"] = matched.get("id", "")
            n["coverage_label"] = (
                "covered (extension of existing entry)"
                if _is_extension_notice(n.get("title", ""))
                else "covered (entity present)"
            )
        elif conf:
            n["covered"] = True
            user = conf.get("confirmed_by") or "user"
            n["coverage_label"] = f"confirmed by {user}; entity not found in list"
        else:
            n["covered"] = False
            n["coverage_label"] = f"UPDATE_DUE ({ent})" if ent else "UPDATE_DUE"

    newest_seen = max(dated, key=lambda n: n["date"])
    latest_seen = newest_seen["date"]
    latest_title = newest_seen.get("title", "")
    latest_so = newest_seen.get("so_number", "")
    newer = [n for n in dated if n["date"] > (last_copy_date or "")]
    uncovered_newer = [n for n in newer if not n.get("covered")]
    primary_route = routes_parsed[0] if routes_parsed else routes_reached[0]

    if uncovered_newer:
        newest = max(uncovered_newer, key=lambda n: n["date"])
        missing_ent = newest.get("extracted_entity", "")
        ent_note = f" — missing entity: {missing_ent}" if missing_ent else ""
        msg = (
            f"New UAPA notification found ({newest['date']}, {newest['title']}{ent_note}): "
            f"our list may be out of date. Update lists, and check the official page."
        )
        return {
            "status": "UPDATE_DUE",
            "update_due": True,
            "needs_help": False,
            "covered_by_mha_copy": False,
            "last_checked": now_iso,
            "last_notification_date_seen": latest_seen,
            "last_notification_title_seen": latest_title,
            "last_notification_so_seen": latest_so,
            "route_used": primary_route,
            "routes_used": routes_parsed or routes_reached,
            "tried": tried,
            "findings": merged,
            "newer_findings": uncovered_newer,
            "banner": msg,
            "message": msg,
        }

    secondary_notices: List[Dict[str, Any]] = []
    if include_secondary:
        secondary_notices = check_secondary_change_notices(
            last_copy_date=last_copy_date,
            latest_gazette_date=latest_seen,
            routes_cfg=routes,
            fetcher=fetcher,
        )

    coverage_notes = [n["coverage_label"] for n in newer if n.get("coverage_label")]
    cov_suffix = f"; {'; '.join(coverage_notes)}" if coverage_notes else ""
    return {
        "status": "OK",
        "update_due": False,
        "needs_help": False,
        "covered_by_mha_copy": True,
        "last_checked": now_iso,
        "last_notification_date_seen": latest_seen,
        "last_notification_title_seen": latest_title,
        "last_notification_so_seen": latest_so,
        "route_used": primary_route,
        "routes_used": routes_parsed or routes_reached,
        "tried": tried,
        "findings": merged,
        "newer_findings": [],
        "secondary_notices": secondary_notices,
        "banner": "",
        "message": (
            f"e-Gazette check OK via {primary_route} "
            f"({len(merged)} UAPA notifications; latest {latest_seen} covered by our MHA copy{cov_suffix})"
        ),
    }

