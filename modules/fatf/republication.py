"""
FATF Official Republications Ingestion & Reconciliation Module (Section 1A).
Priority order:
1. HM Treasury "Money Laundering Advisory Notice: High Risk Third Countries" on GOV.UK
   via GOV.UK Content API (https://www.gov.uk/api/content/<path>).
2. IFSCA press release (ifsca.gov.in)
3. FinCEN news release (fincen.gov)
4. User-assisted import fallback

Rules:
- Parse country names and map to ISO codes with existing country aliases.
- Attribution formatted as: "FATF lists (<Plenary Date>) — via <Publisher>, updated <Date>"
- Cross-check with secondary source; if disagreement, flag ⚪ with difference.
- Republication lag: "FATF update due" between plenary end and publication of new notice.
- Disallows unofficial aggregators as primary source.
"""

from datetime import datetime, timezone
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)

HMT_CONTENT_API_URL = (
    "https://www.gov.uk/api/content/government/publications/"
    "money-laundering-advisory-notice-high-risk-third-countries--2"
)
HMT_DOC_API_URL = (
    "https://www.gov.uk/api/content/government/publications/"
    "money-laundering-advisory-notice-high-risk-third-countries--2/"
    "money-laundering-advisory-notice-high-risk-third-countries--2"
)

COUNTRY_TO_ISO = {
    "democratic people's republic of korea": "KP",
    "democratic people's republic of korea (dprk)": "KP",
    "democratic peoples republic of korea": "KP",
    "north korea": "KP",
    "dprk": "KP",
    "korea, democratic people's republic of": "KP",
    "iran": "IR",
    "islamic republic of iran": "IR",
    "myanmar": "MM",
    "burma": "MM",
    "algeria": "DZ",
    "angola": "AO",
    "bolivia": "BO",
    "bosnia and herzegovina": "BA",
    "british virgin islands": "VG",
    "virgin islands (uk)": "VG",
    "virgin islands uk": "VG",
    "virgin islands, british": "VG",
    "bulgaria": "BG",
    "burkina faso": "BF",
    "cameroon": "CM",
    "côte d'ivoire": "CI",
    "cote d'ivoire": "CI",
    "cote d ivoire": "CI",
    "ivory coast": "CI",
    "croatia": "HR",
    "democratic republic of the congo": "CD",
    "dr congo": "CD",
    "congo, democratic republic of the": "CD",
    "haiti": "HT",
    "iraq": "IQ",
    "kenya": "KE",
    "kuwait": "KW",
    "lao pdr": "LA",
    "laos": "LA",
    "lebanon": "LB",
    "mali": "ML",
    "monaco": "MC",
    "mozambique": "MZ",
    "namibia": "NA",
    "nepal": "NP",
    "nigeria": "NG",
    "papua new guinea": "PG",
    "philippines": "PH",
    "senegal": "SN",
    "south africa": "ZA",
    "south sudan": "SS",
    "syria": "SY",
    "syrian arab republic": "SY",
    "tanzania": "TZ",
    "venezuela": "VE",
    "vietnam": "VN",
    "yemen": "YE",
}

DISALLOWED_AGGREGATOR_KEYWORDS = [
    "opensanctions",
    "sanctions_aggregator",
    "unofficial_api",
    "third_party_scraper",
    "scraped_dump",
    "unofficial-aggregator",
    "aggregator",
]


def validate_primary_source_allowed(source_name_or_url: str) -> bool:
    """Refuse unofficial aggregators as the primary source for FATF data."""
    lower = source_name_or_url.lower()
    for kw in DISALLOWED_AGGREGATOR_KEYWORDS:
        if kw in lower:
            raise PermissionError(f"Aggregator sites are not permitted as primary data sources: '{source_name_or_url}'")
    return True


def set_primary_data_source(source_url: str) -> None:
    """Configure primary data source, verifying it is official and not an unofficial aggregator."""
    validate_primary_source_allowed(source_url)



def map_country_to_iso(name: str) -> str:
    clean = re.sub(r"[^\w\s]", "", name.strip().lower())
    clean_no_apos = name.strip().lower().replace("’", "'").replace("‘", "'")
    return COUNTRY_TO_ISO.get(clean, COUNTRY_TO_ISO.get(clean_no_apos, "UNMAPPED"))


def parse_hm_treasury_html(body_html: str, updated_at: Optional[str] = None) -> Dict[str, Any]:
    """Parse jurisdictions from HM Treasury notice HTML body or GOV.UK Content API JSON."""
    black_list: List[str] = []
    grey_list: List[str] = []

    raw_str = (body_html or "").strip()
    if raw_str.startswith("{"):
        try:
            payload = json.loads(raw_str)
            if isinstance(payload, dict) and isinstance(payload.get("details"), dict):
                raw_str = payload["details"].get("body", "") or ""
                if not updated_at:
                    updated_at = payload.get("public_updated_at") or payload.get("updated_at")
        except (ValueError, TypeError) as exc:
            logger.warning("Failed to parse HM Treasury Content API JSON: %s", exc)
            raise ValueError(f"Invalid HM Treasury JSON payload: {exc}") from exc

    # Clean HTML entities and non-ascii apostrophes/quotes
    text = (
        raw_str.replace("&rsquo;", "'")
        .replace("&#039;", "'")
        .replace("&lsquo;", "'")
        .replace("\ufffd", "'")
        .replace("’", "'")
        .replace("‘", "'")
    )

    # 1. Match Increased Monitoring section: take the first <ul> immediately under the heading
    im_match = re.search(
        r'<h[234][^>]*id="jurisdictions-under-increased-monitoring"[^>]*>.*?</h[234]>\s*<ul>(.*?)</ul>',
        text,
        re.DOTALL | re.IGNORECASE,
    )
    if im_match:
        items = re.findall(r'<li>(.*?)</li>', im_match.group(1))
        for item in items:
            clean = re.sub(r'<[^>]+>', '', item).replace("\ufffd", "'").replace("’", "'").replace("‘", "'").strip()
            if clean and clean not in grey_list:
                grey_list.append(clean)

    # 2. Match Call for Action section: take the first <ul> immediately under the heading
    cfa_match = re.search(
        r'<h[234][^>]*id="high-risk-jurisdictions-subject-to-a-call-for-action"[^>]*>.*?</h[234]>\s*<ul>(.*?)</ul>',
        text,
        re.DOTALL | re.IGNORECASE,
    )
    if cfa_match:
        items = re.findall(r'<li>(.*?)</li>', cfa_match.group(1))
        for item in items:
            clean = re.sub(r'<[^>]+>', '', item).replace("\ufffd", "'").replace("’", "'").replace("‘", "'").strip()
            if clean and clean not in black_list:
                black_list.append(clean)

    # Extract plenary statement date from body e.g. "On 30 October 2026, the FATF published"
    plenary_m = re.search(r'On\s+(\d{1,2}\s+[A-Za-z]+\s+202\d),\s+the\s+FATF', text)
    plenary_date = plenary_m.group(1) if plenary_m else ""

    pub_date_str = str(updated_at)[:10] if updated_at else ""
    iso_date = pub_date_str
    if plenary_date:
        try:
            iso_date = datetime.strptime(plenary_date, "%d %B %Y").strftime("%Y-%m-%d")
        except ValueError:
            pass

    attribution = (
        f"FATF lists ({plenary_date or iso_date} plenary) — via HM Treasury advisory notice"
        + (f", updated {pub_date_str}" if pub_date_str else "")
    )

    return {
        "statement_date": iso_date,
        "raw_statement_date": plenary_date,
        "updated_at": pub_date_str,
        "attribution": attribution,
        "black_list": black_list,
        "grey_list": grey_list,
        "black_list_iso": [map_country_to_iso(c) for c in black_list],
        "grey_list_iso": [map_country_to_iso(c) for c in grey_list],
    }


def parse_hm_treasury_fixture(fixture_path: Optional[Path] = None) -> Dict[str, Any]:
    """Parse fixture copy of HM Treasury Content API response for offline verification."""
    p = fixture_path or Path(__file__).resolve().parent.parent.parent / "tests" / "fixtures" / "hm_treasury_fatf_june_2026.json"
    if not p.is_file():
        raise FileNotFoundError(f"HM Treasury FATF fixture not found at {p}")
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    body = data.get("details", {}).get("body", "")
    updated_at = data.get("public_updated_at", "2026-06-22T10:00:07+01:00")
    return parse_hm_treasury_html(body, updated_at)


def cross_check_fatf_sources(
    primary: Dict[str, Any],
    secondary: Dict[str, Any],
) -> Dict[str, Any]:
    """Cross-check two official republications. If they disagree, show ⚪ with difference."""
    p_black = set(primary.get("black_list_iso") or [map_country_to_iso(c) for c in primary.get("black_list", [])])
    s_black = set(secondary.get("black_list_iso") or [map_country_to_iso(c) for c in secondary.get("black_list", [])])
    p_grey = set(primary.get("grey_list_iso") or [map_country_to_iso(c) for c in primary.get("grey_list", [])])
    s_grey = set(secondary.get("grey_list_iso") or [map_country_to_iso(c) for c in secondary.get("grey_list", [])])

    diff_black = p_black.symmetric_difference(s_black)
    diff_grey = p_grey.symmetric_difference(s_grey)

    if diff_black or diff_grey:
        diff_desc = []
        if diff_black:
            diff_desc.append(f"Call-for-action discrepancy: {sorted(list(diff_black))}")
        if diff_grey:
            diff_desc.append(f"Increased-monitoring discrepancy: {sorted(list(diff_grey))}")
        return {
            "agreed": False,
            "status": "DISAGREEMENT",
            "tier_icon": "⚪",
            "status_symbol": "⚪",
            "note": f"Discrepancy: {'; '.join(diff_desc)}",
            "message": f"Cross-check disagreement ({'; '.join(diff_desc)}). Manual review required.",
            "discrepancies": {"black_list": list(diff_black), "grey_list": list(diff_grey)},
        }

    return {
        "agreed": True,
        "status": "AGREED",
        "tier_icon": "✅",
        "status_symbol": "OK",
        "note": "Primary and secondary official republications match completely.",
        "message": "Primary and secondary official republications match completely.",
        "discrepancies": {},
    }


def evaluate_republication_lag(
    current_notice_date: Any,
    last_plenary_end: Any,
    as_of_date: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Republication lag rule:
    From the day after a plenary until a republication dated after that plenary is found,
    show 'FATF update due'.
    """
    def _to_dt(val: Any) -> datetime:
        if isinstance(val, datetime):
            return val
        if isinstance(val, str):
            # Parse YYYY-MM-DD
            parts = val.split("T")[0].split("-")
            return datetime(int(parts[0]), int(parts[1]), int(parts[2]), tzinfo=timezone.utc)
        return datetime.now(timezone.utc)

    notice_dt = _to_dt(current_notice_date) if current_notice_date else None
    plenary_end_dt = _to_dt(last_plenary_end)
    now_dt = _to_dt(as_of_date) if as_of_date else datetime.now(timezone.utc)

    if now_dt > plenary_end_dt:
        if not notice_dt or notice_dt <= plenary_end_dt:
            return {
                "update_due": True,
                "status_label": "FATF update due",
                "note": "Plenary concluded; awaiting official post-plenary republication notice.",
            }
    return {
        "update_due": False,
        "status_label": "Current",
        "note": "Current republication notice is up to date.",
    }


def _strip_html_text(raw_html: str) -> str:
    txt = (
        (raw_html or "")
        .replace("&rsquo;", "'")
        .replace("&#039;", "'")
        .replace("&lsquo;", "'")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("&amp;", "&")
    )
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


def _extract_countries_from_clause(clause: str) -> List[str]:
    """Extract known country names/aliases from a prose sentence or list."""
    found: List[str] = []
    low = re.sub(r"\s+", " ", clause.lower().replace("\u2019", "'").replace("\u2018", "'"))
    for alias in sorted(COUNTRY_TO_ISO.keys(), key=len, reverse=True):
        if re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", low):
            iso = COUNTRY_TO_ISO[alias]
            if iso not in [COUNTRY_TO_ISO.get(x.lower()) for x in found]:
                found.append(alias.title())
    return found


def _extract_plenary_iso_date(text: str) -> str:
    m = re.search(
        r"(?:On|dated|published|Release)\s+(\d{1,2}\s+[A-Za-z]+\s+202\d|[A-Za-z]+\s+\d{1,2},\s+202\d)",
        text,
        re.I,
    )
    if not m:
        m = re.search(r"(\d{1,2}\s+[A-Za-z]+\s+202\d|[A-Za-z]+\s+\d{1,2},\s+202\d)", text, re.I)
    if not m:
        return ""
    raw_d = m.group(1).strip()
    for fmt in ("%d %B %Y", "%B %d, %Y", "%d %b %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(raw_d, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def parse_ifsca_fatf_html(body_html: str, source_url: str = "") -> Dict[str, Any]:
    """Parse IFSCA FATF plenary press release/circular HTML into black/grey ISO sets."""
    text = _strip_html_text(body_html)
    iso_date = _extract_plenary_iso_date(text)

    black_list: List[str] = []
    grey_list: List[str] = []

    cfa_m = re.search(
        r"(?:High[- ]Risk Jurisdictions Subject to a Call for Action|Call for Action)(.*?)(?:Jurisdictions under Increased Monitoring|Increased Monitoring|$)",
        text,
        re.I,
    )
    if cfa_m:
        black_list = _extract_countries_from_clause(cfa_m.group(1))

    im_m = re.search(
        r"(?:Jurisdictions under Increased Monitoring|Increased Monitoring)(.*?)(?:FATF|IFSCA|Note|$)",
        text,
        re.I,
    )
    if im_m:
        grey_list = _extract_countries_from_clause(im_m.group(1))

    return {
        "source": "IFSCA",
        "source_url": source_url,
        "statement_date": iso_date,
        "black_list": black_list,
        "grey_list": grey_list,
        "black_list_iso": sorted({map_country_to_iso(c) for c in black_list if map_country_to_iso(c) != "UNMAPPED"}),
        "grey_list_iso": sorted({map_country_to_iso(c) for c in grey_list if map_country_to_iso(c) != "UNMAPPED"}),
        "grey_list_partial": False,
    }


def parse_fincen_fatf_html(body_html: str, source_url: str = "") -> Dict[str, Any]:
    """Parse FinCEN FATF news release/advisory HTML into call-for-action and increased-monitoring sets."""
    text = _strip_html_text(body_html)
    iso_date = _extract_plenary_iso_date(text)

    black_list: List[str] = []
    grey_list: List[str] = []
    removed_grey: List[str] = []
    grey_partial = False

    for cfa_m in re.finditer(
        r"High[- ]Risk Jurisdictions Subject to a Call for Action[^.]{0,160}(?:remains the same,?\s*with|includes?|are|:)\s*([^.]+)",
        text,
        re.I,
    ):
        for c in _extract_countries_from_clause(cfa_m.group(1)):
            if c not in black_list:
                black_list.append(c)

    rem_m = re.search(
        r"removed\s+([^.]+?)\s+from\s+(?:its\s+list\s+of\s+)?Jurisdictions\s+Under\s+Increased\s+Monitoring",
        text,
        re.I,
    )
    if rem_m:
        removed_grey = _extract_countries_from_clause(rem_m.group(1))
        grey_partial = True

    im_full_m = re.search(
        r"Jurisdictions\s+Under\s+Increased\s+Monitoring\s*(?:now\s+includes?|:)\s*([^.]+)",
        text,
        re.I,
    )
    if im_full_m:
        grey_list = _extract_countries_from_clause(im_full_m.group(1))
        grey_partial = False

    return {
        "source": "FinCEN",
        "source_url": source_url,
        "statement_date": iso_date,
        "black_list": black_list,
        "grey_list": grey_list,
        "removed_grey": removed_grey,
        "black_list_iso": sorted({map_country_to_iso(c) for c in black_list if map_country_to_iso(c) != "UNMAPPED"}),
        "grey_list_iso": sorted({map_country_to_iso(c) for c in grey_list if map_country_to_iso(c) != "UNMAPPED"}),
        "removed_grey_iso": sorted({map_country_to_iso(c) for c in removed_grey if map_country_to_iso(c) != "UNMAPPED"}),
        "grey_list_partial": grey_partial,
    }


def reconcile_fatf_cross_checks(
    primary: Dict[str, Any],
    ifsca_result: Optional[Dict[str, Any]] = None,
    fincen_result: Optional[Dict[str, Any]] = None,
    ifsca_error: Optional[str] = None,
    fincen_error: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Compare primary HM Treasury FATF lists against IFSCA and FinCEN for the same plenary.
    - All agree -> 'Verified against HM Treasury and <IFSCA / FinCEN / both>' (with plenary date).
    - Source has not published same plenary -> 'Cross-check pending (<source> not yet published)'.
    - Disagreement -> 'FATF lists differ between sources: review' + exact country diffs + amber state.
    - Fetch/parse error -> 'Cross-check not completed (<reason>)', never verified.
    """
    plenary_date = str(primary.get("statement_date") or "")
    p_black = {map_country_to_iso(c) for c in primary.get("black_list", [])} - {"UNMAPPED"}
    p_grey = {map_country_to_iso(c) for c in primary.get("grey_list", [])} - {"UNMAPPED"}

    agreed_sources: List[str] = []
    pending_sources: List[str] = []
    error_reasons: List[str] = []
    discrepancies: List[str] = []

    for src_label, res, err in (
        ("IFSCA", ifsca_result, ifsca_error),
        ("FinCEN", fincen_result, fincen_error),
    ):
        if err:
            error_reasons.append(f"{src_label}: {err}")
            continue
        if not res or not res.get("statement_date"):
            pending_sources.append(src_label)
            continue
        if plenary_date and res["statement_date"] < plenary_date:
            pending_sources.append(src_label)
            continue

        s_black = set(res.get("black_list_iso") or [])
        s_grey = set(res.get("grey_list_iso") or [])
        diff_b = sorted(p_black.symmetric_difference(s_black))
        if diff_b:
            discrepancies.append(f"{src_label} Call-for-Action differs on {diff_b}")

        if res.get("grey_list_partial"):
            rem_g = set(res.get("removed_grey_iso") or [])
            still_present = sorted(p_grey.intersection(rem_g))
            if still_present:
                discrepancies.append(f"{src_label} reports removed from Increased Monitoring: {still_present}")
        elif s_grey:
            diff_g = sorted(p_grey.symmetric_difference(s_grey))
            if diff_g:
                discrepancies.append(f"{src_label} Increased-Monitoring differs on {diff_g}")

        if not discrepancies or (not diff_b and not (res.get("grey_list_partial") and p_grey.intersection(set(res.get("removed_grey_iso") or []))) and (res.get("grey_list_partial") or not s_grey or p_grey == s_grey)):
            agreed_sources.append(src_label)

    if discrepancies:
        detail = "; ".join(discrepancies)
        return {
            "status": "DISAGREEMENT",
            "agreed": False,
            "plenary_date": plenary_date,
            "label": f"FATF lists differ between sources: review ({detail})",
            "source_state_override": "UPDATE_DUE_REVIEW",
            "discrepancies": discrepancies,
            "agreed_sources": agreed_sources,
            "pending_sources": pending_sources,
            "errors": error_reasons,
        }

    if error_reasons and not agreed_sources:
        return {
            "status": "NOT_COMPLETED",
            "agreed": False,
            "plenary_date": plenary_date,
            "label": f"Cross-check not completed ({'; '.join(error_reasons)})",
            "source_state_override": None,
            "discrepancies": [],
            "agreed_sources": [],
            "pending_sources": pending_sources,
            "errors": error_reasons,
        }

    parts: List[str] = []
    if len(agreed_sources) == 2:
        parts.append(f"Verified against HM Treasury and both (IFSCA & FinCEN) (plenary {plenary_date})" if plenary_date else "Verified against HM Treasury and both (IFSCA & FinCEN)")
    elif len(agreed_sources) == 1:
        parts.append(f"Verified against HM Treasury and {agreed_sources[0]} (plenary {plenary_date})" if plenary_date else f"Verified against HM Treasury and {agreed_sources[0]}")

    if pending_sources:
        parts.append(f"Cross-check pending ({', '.join(pending_sources)} not yet published)")
    if error_reasons:
        parts.append(f"Cross-check not completed ({'; '.join(error_reasons)})")

    if not parts:
        parts.append("Cross-check pending (IFSCA and FinCEN not yet published)")

    status = "VERIFIED" if len(agreed_sources) == 2 and not error_reasons else ("PARTIAL_VERIFIED" if agreed_sources else "PENDING")
    return {
        "status": status,
        "agreed": True,
        "plenary_date": plenary_date,
        "label": "; ".join(parts),
        "source_state_override": None,
        "discrepancies": [],
        "agreed_sources": agreed_sources,
        "pending_sources": pending_sources,
        "errors": error_reasons,
    }


def _discover_latest_url(html: str, base_url: str, pattern: str) -> Optional[str]:
    m = re.search(pattern, html, re.I)
    if not m:
        return None
    href = m.group(1).strip()
    if href.startswith("http"):
        return href
    return urllib.parse.urljoin(base_url, href)


def fetch_and_cross_check_fatf(
    primary: Dict[str, Any],
    cross_check_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fetch IFSCA & FinCEN FATF pages via safe_http_get and compare with primary HM Treasury data."""
    from modules.common.http_client import safe_http_get

    cfg = cross_check_cfg or {}
    ifsca_res: Optional[Dict[str, Any]] = None
    fincen_res: Optional[Dict[str, Any]] = None
    ifsca_err: Optional[str] = None
    fincen_err: Optional[str] = None

    # 1. IFSCA
    ifsca_cfg = cfg.get("ifsca", {})
    ifsca_url = ifsca_cfg.get("search_url") or ifsca_cfg.get("listing_url") or "https://ifsca.gov.in/PressRelease/Index/MEdJSLhva0M=?paginationRequest.SearchText=FATF"
    try:
        resp = safe_http_get(ifsca_url, allowed_domains=["ifsca.gov.in"], timeout=15)
        pat = ifsca_cfg.get("discovery", r'href=(?:["\']([^"\']*PressRelease[^"\']*)["\']|([^\s>]*PressRelease[^\s>]*))')
        target = _discover_latest_url(resp.text, "https://ifsca.gov.in/", pat)
        if target and target != ifsca_url and "fatf" in target.lower():
            resp2 = safe_http_get(target, allowed_domains=["ifsca.gov.in"], timeout=15)
            ifsca_res = parse_ifsca_fatf_html(resp2.text, source_url=target)
        else:
            ifsca_res = parse_ifsca_fatf_html(resp.text, source_url=ifsca_url)
    except Exception as exc:
        ifsca_err = str(exc)

    # 2. FinCEN
    fincen_cfg = cfg.get("fincen", {})
    fincen_listing = fincen_cfg.get("listing_url") or "https://www.fincen.gov/news/news-releases"
    try:
        resp = safe_http_get(fincen_listing, allowed_domains=["fincen.gov"], timeout=15)
        m = re.search(
            r'href=(?:["\']([^"\']*financial-action-task-force[^"\']*)["\']|([^\s>]*financial-action-task-force[^\s>]*))',
            resp.text,
            re.I,
        )
        target = None
        if m:
            raw_href = m.group(1) or m.group(2)
            target = urllib.parse.urljoin("https://www.fincen.gov/", raw_href)
        elif fincen_cfg.get("fallback_urls"):
            target = fincen_cfg["fallback_urls"][0]
        if target:
            resp2 = safe_http_get(target, allowed_domains=["fincen.gov"], timeout=15)
            fincen_res = parse_fincen_fatf_html(resp2.text, source_url=target)
        else:
            fincen_res = parse_fincen_fatf_html(resp.text, source_url=fincen_listing)
    except Exception as exc:
        fincen_err = str(exc)

    out = reconcile_fatf_cross_checks(
        primary,
        ifsca_result=ifsca_res,
        fincen_result=fincen_res,
        ifsca_error=ifsca_err,
        fincen_error=fincen_err,
    )
    out["ifsca_result"] = ifsca_res
    out["fincen_result"] = fincen_res
    return out
