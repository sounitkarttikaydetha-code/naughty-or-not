"""
Read-only Regulatory Source Update Check & Freshness Auditor.
- Connects to official publisher endpoints and landing pages (read-only)
- Discovers active links and extracts publisher publication dates from content or HTTP Last-Modified
- Reads local app-copy dates from local file content / sources_state.json (never hardcoded)
- Compares local file SHA-256 with raw_index.db source_meta hash
- NEVER writes to sources_state.json, NEVER downloads/overwrites app data, NEVER rebuilds indexes.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Tuple
import urllib.error
import urllib.request

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

try:
    import truststore
    truststore.inject_into_ssl()
except Exception:
    pass

from modules.common.source_manager import (
    USER_AGENT,
    BROWSER_USER_AGENT,
    SourceManager,
    check_domain_allowed,
    compute_sha256,
    extract_publication_date,
    get_source_file_path,
)
from modules.india.mha_discovery import discover_ctcr_links, get_nia_mirror_entry

FRIENDLY_NAMES = {
    "us_ofac": "US Treasury (OFAC SDN)",
    "us_csl": "US CSL (ITA)",
    "uk_csl": "UK Sanctions List (FCDO)",
    "eu_csl": "EU Consolidated List (European Commission — DG FISMA)",
    "un_csl": "UN Sanctions List (UNSC)",
    "in_mha_first_schedule": "India MHA 1st Schedule (Terrorist Orgs)",
    "in_mha_fourth_schedule": "India MHA 4th Schedule (Individual Terrorists)",
    "in_mha_unlawful_assoc": "India MHA Unlawful Associations",
    "bis_aircraft": "US BIS Aircraft List",
    "bis_tdo": "US BIS Temporary Denial Orders",
    "eu_air_safety_list": "EU Air Safety List (DG MOVE)",
    "faa_iasa": "FAA IASA Country Categories",
    "fatf_jurisdictions": "FATF High-Risk & Monitored Jurisdictions",
    "eu_high_risk_third_countries": "EU High-Risk Third Countries (DG FISMA)",
    "os_bulk": "OpenSanctions Bulk Data",
}


def _open_url_with_ua_policy(url: str, allowed_domains: List[str], method: str = "GET", headers: Optional[Dict[str, str]] = None, timeout: int = 20):
    base_headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if headers:
        base_headers.update(headers)
    req = urllib.request.Request(url, headers=base_headers, method=method)
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as he:
        if he.code == 403 and check_domain_allowed(url, allowed_domains):
            fb_headers = dict(base_headers)
            fb_headers["User-Agent"] = BROWSER_USER_AGENT
            return urllib.request.urlopen(urllib.request.Request(url, headers=fb_headers, method=method), timeout=timeout)
        raise


def _parse_http_last_modified(resp) -> Optional[str]:
    last_mod = resp.headers.get("Last-Modified")
    if not last_mod:
        return None
    for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%a, %d %b %Y %H:%M:%S GMT"):
        try:
            return datetime.strptime(last_mod.strip(), fmt).strftime("%Y-%m-%d")
        except Exception:
            continue
    return None


def fetch_publisher_live(source_id: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    """Read-only probe of publisher endpoint to retrieve latest publication date and URL."""
    allowed_domains = spec.get("allowed_domains", [])
    candidate_urls = spec.get("candidate_urls", [])
    res = {
        "url_tried": candidate_urls[0] if candidate_urls else spec.get("landing_page", ""),
        "discovered_link": "—",
        "http_status": 0,
        "publisher_date": "Not stated by publisher",
        "file_read": spec.get("expected", {}).get("format", "").upper(),
        "error": None,
    }

    try:
        if source_id == "us_ofac":
            url = candidate_urls[0] if candidate_urls else "https://www.treasury.gov/ofac/downloads/sdn.csv"
            res["url_tried"] = url
            with _open_url_with_ua_policy(url, allowed_domains, method="HEAD") as resp:
                res["http_status"] = resp.status
                res["publisher_date"] = _parse_http_last_modified(resp) or "Not stated by publisher"
                res["discovered_link"] = resp.geturl()
                res["file_read"] = "sdn.csv"

        elif source_id == "us_csl":
            url = candidate_urls[0] if candidate_urls else "https://data.trade.gov/downloadable_consolidated_screening_list/v1/consolidated.csv"
            res["url_tried"] = url
            with _open_url_with_ua_policy(url, allowed_domains, headers={"Range": "bytes=0-1024"}) as resp:
                res["http_status"] = 200 if resp.status in (200, 206) else resp.status
                res["publisher_date"] = _parse_http_last_modified(resp) or "Not stated by publisher"
                res["discovered_link"] = resp.geturl()
                res["file_read"] = "consolidated.csv"

        elif source_id == "uk_csl":
            url = candidate_urls[0] if candidate_urls else "https://sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.csv"
            res["url_tried"] = url
            with _open_url_with_ua_policy(url, allowed_domains) as resp:
                res["http_status"] = resp.status
                chunk = resp.read(2048).decode("utf-8", errors="replace")
                m = re.search(r"Report Date:\s*([0-3]?\d)-([A-Za-z]{3})-(202\d)", chunk)
                if m:
                    dt = datetime.strptime(f"{m.group(1)}-{m.group(2)}-{m.group(3)}", "%d-%b-%Y")
                    res["publisher_date"] = dt.strftime("%Y-%m-%d")
                else:
                    res["publisher_date"] = _parse_http_last_modified(resp) or "Not stated by publisher"
                res["discovered_link"] = resp.geturl()
                res["file_read"] = "UK-Sanctions-List.csv"

        elif source_id == "eu_csl":
            url = candidate_urls[0] if candidate_urls else "https://webgate.ec.europa.eu/fsd/fsf/public/files/xmlFullSanctionsList_1_1/content?token=dG9rZW4tMjAxNw"
            res["url_tried"] = url
            with _open_url_with_ua_policy(url, allowed_domains) as resp:
                res["http_status"] = resp.status
                chunk = resp.read(4096).decode("utf-8", errors="replace")
                m = re.search(r'generationDate="([^"]+)"', chunk)
                res["publisher_date"] = m.group(1)[:10] if m else (_parse_http_last_modified(resp) or "Not stated by publisher")
                res["discovered_link"] = resp.geturl()
                res["file_read"] = "xmlFullSanctionsList_1_1"

        elif source_id == "un_csl":
            url = candidate_urls[0] if candidate_urls else "https://scsanctions.un.org/resources/xml/en/consolidated.xml"
            res["url_tried"] = url
            with _open_url_with_ua_policy(url, allowed_domains) as resp:
                res["http_status"] = resp.status
                chunk = resp.read(4096).decode("utf-8", errors="replace")
                m = re.search(r'dateGenerated="([^"]+)"', chunk)
                res["publisher_date"] = m.group(1)[:10] if m else (_parse_http_last_modified(resp) or "Not stated by publisher")
                res["discovered_link"] = resp.geturl()
                res["file_read"] = "consolidated.xml"

        elif source_id in ("in_mha_first_schedule", "in_mha_fourth_schedule", "in_mha_unlawful_assoc"):
            landing = spec.get("landing_page") or "https://www.mha.gov.in/index.php/counter-terrorism-counter-radicalization-division"
            res["url_tried"] = landing
            try:
                with _open_url_with_ua_policy(landing, allowed_domains, timeout=10) as resp:
                    res["http_status"] = resp.status
                    html = resp.read().decode("utf-8", errors="replace")
                    discovered = discover_ctcr_links(html)
                    key_map = {
                        "in_mha_first_schedule": "first_schedule",
                        "in_mha_fourth_schedule": "fourth_schedule",
                        "in_mha_unlawful_assoc": "unlawful_associations",
                    }
                    doc_url = discovered.get(key_map[source_id], "")
                    res["discovered_link"] = doc_url or landing
                    res["publisher_date"] = "Not stated by publisher"
                    if doc_url and check_domain_allowed(doc_url, allowed_domains):
                        try:
                            with _open_url_with_ua_policy(doc_url, allowed_domains, timeout=15) as dresp:
                                res["http_status"] = dresp.status
                                raw_bytes = dresp.read()
                                remote_sha = hashlib.sha256(raw_bytes).hexdigest()
                                local_p = get_source_file_path(source_id)
                                local_sha = compute_sha256(local_p) if (local_p and local_p.is_file()) else ""
                                res["remote_sha256"] = remote_sha
                                res["sha256_match"] = (remote_sha == local_sha)
                                if res["sha256_match"] and local_p:
                                    p_date, _ = extract_publication_date(source_id, local_p)
                                    res["publisher_date"] = p_date or "Not stated by publisher"
                                else:
                                    doc_lm = _parse_http_last_modified(dresp)
                                    res["publisher_date"] = doc_lm or "Not stated by publisher"
                        except Exception:
                            pass
            except Exception:
                nia = get_nia_mirror_entry(source_id.replace("in_mha_", ""))
                res["discovered_link"] = f"{nia.get('url', landing)} (NIA mirror)"
                res["publisher_date"] = nia.get("date") or "Not stated by publisher"

        elif source_id in ("bis_aircraft", "eu_air_safety_list", "faa_iasa", "bis_tdo", "eu_high_risk_third_countries"):
            url = (candidate_urls[0] if candidate_urls else spec.get("landing_page", ""))
            res["url_tried"] = url
            if url:
                with _open_url_with_ua_policy(url, allowed_domains, method="HEAD", timeout=15) as resp:
                    res["http_status"] = resp.status
                    res["discovered_link"] = resp.geturl()
                    res["publisher_date"] = _parse_http_last_modified(resp) or "Not stated by publisher"

        elif source_id == "fatf_jurisdictions":
            url = candidate_urls[0] if candidate_urls else "https://www.gov.uk/api/content/government/publications/money-laundering-advisory-notice-high-risk-third-countries--2"
            res["url_tried"] = url
            with _open_url_with_ua_policy(url, allowed_domains, timeout=15) as resp:
                res["http_status"] = resp.status
                j = json.loads(resp.read().decode("utf-8"))
                pub_up = j.get("public_updated_at", "")[:10]
                res["discovered_link"] = url
                res["publisher_date"] = pub_up or "Not stated by publisher"
                res["publisher_notice_date"] = pub_up or ""
                try:
                    from modules.fatf.republication import parse_hm_treasury_html
                    body_html = (j.get("details") or {}).get("body", "")
                    parsed_fatf = parse_hm_treasury_html(body_html, pub_up) if body_html else {}
                    res["publisher_statement_date"] = parsed_fatf.get("statement_date", "")
                except Exception:
                    res["publisher_statement_date"] = ""
                res["file_read"] = "GOV.UK Content API (HM Treasury Advisory Notice)"

        elif source_id == "os_bulk":
            res["url_tried"] = spec.get("landing_page", "")
            res["discovered_link"] = spec.get("file_url_resolved", "")
            res["publisher_date"] = "Opt-in API"
            res["file_read"] = "entities.ftm.json (CC BY-NC 4.0)"

    except Exception as e:
        res["error"] = str(e)

    return res


def compute_age_days(date_str: str, now: datetime) -> str:
    try:
        dt = datetime.strptime(date_str[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        days = int((now - dt).total_seconds() / 86400.0)
        return f"{max(0, days)}d"
    except Exception:
        return "—"


def compute_age_hours(dt_str: str, now: datetime) -> str:
    if not dt_str:
        return "Never"
    try:
        dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
        hrs = int((now - dt).total_seconds() / 3600.0)
        if hrs >= 24:
            return f"{hrs // 24}d"
        return f"{max(0, hrs)}h"
    except Exception:
        return "—"


def evaluate_fatf_freshness(
    pub_notice_date: str,
    pub_statement_date: str,
    local_notice_date: str,
    local_statement_date: str,
) -> Tuple[str, Optional[str]]:
    """Compare FATF notice_date vs notice_date and statement_date vs statement_date."""
    if pub_notice_date and local_notice_date and pub_notice_date > local_notice_date:
        return (
            f"STALE: Publisher notice {pub_notice_date} > local {local_notice_date}",
            f"fatf_jurisdictions: Newer publisher notice {pub_notice_date} > local {local_notice_date}",
        )
    if pub_statement_date and local_statement_date and pub_statement_date > local_statement_date:
        return (
            f"STALE: Publisher statement {pub_statement_date} > local {local_statement_date}",
            f"fatf_jurisdictions: Newer publisher statement {pub_statement_date} > local {local_statement_date}",
        )
    return "Current", None


def run_live_audit() -> Tuple[List[Dict[str, Any]], List[str]]:
    """Run strictly read-only source freshness audit. Never writes to sources_state.json."""
    sm = SourceManager()
    registry = sm.registry
    now_utc = datetime.now(timezone.utc)

    from modules.raw_search.engine import RawSearchEngine
    raw_engine = RawSearchEngine()
    idx_statuses = raw_engine.get_source_statuses()

    table_rows = []
    anomalies = []

    for s_id, spec in registry.items():
        fname = FRIENDLY_NAMES.get(s_id, s_id)
        current_state = sm.get_source_state(s_id)
        fpath = get_source_file_path(s_id)

        # Read app_copy_date from actual file content, else state publication_date
        file_date, _ = extract_publication_date(s_id, fpath)
        if file_date and file_date != "Not stated by publisher":
            app_copy_date = file_date
        else:
            app_copy_date = current_state.get("publication_date") or "Not stated by publisher"

        last_verified_str = current_state.get("last_verified_at") or ""
        meta = fetch_publisher_live(s_id, spec)
        pub_date = meta["publisher_date"]
        status_code = meta["http_status"]

        data_age_str = compute_age_days(app_copy_date, now_utc)
        last_checked_str = compute_age_hours(last_verified_str, now_utc)

        if spec.get("opt_in_only") or s_id == "os_bulk":
            status_disp = "Opt-in (license guard active)"
        elif meta["error"]:
            if "429" in str(meta["error"]):
                status_disp = "Rate-limited (HTTP 429, transient)"
            else:
                status_disp = f"FAIL: {meta['error']}"
                anomalies.append(f"{s_id}: Connection failed ({meta['error']})")
        elif s_id == "eu_high_risk_third_countries":
            from modules.screening.country import CountryEngine
            eu_hr = CountryEngine().check_eu_high_risk("India")
            if eu_hr.get("eu_high_risk_stale"):
                status_disp = "EU high-risk list: update due"
                anomalies.append("eu_high_risk_third_countries: EU high-risk list: update due")
            else:
                status_disp = "Country risk flag (manually verified list)"
        elif s_id == "fatf_jurisdictions":
            local_notice = ""
            local_statement = app_copy_date if app_copy_date != "Not stated by publisher" else ""
            if fpath and fpath.is_file():
                try:
                    fcfg = json.loads(fpath.read_text(encoding="utf-8"))
                    local_notice = fcfg.get("notice_date") or fcfg.get("updated_at") or ""
                    local_statement = fcfg.get("statement_date") or local_statement
                except Exception:
                    pass
            status_disp, anom = evaluate_fatf_freshness(
                meta.get("publisher_notice_date") or (pub_date if pub_date != "Not stated by publisher" else ""),
                meta.get("publisher_statement_date") or "",
                local_notice,
                local_statement,
            )
            if anom:
                anomalies.append(anom)
        elif pub_date not in ("Not stated by publisher", "Unverified", "Opt-in API") and app_copy_date not in ("Not stated by publisher", ""):
            if pub_date > app_copy_date:
                status_disp = f"STALE: Publisher {pub_date} > local {app_copy_date}"
                anomalies.append(f"{s_id}: Newer publisher copy {pub_date} > local {app_copy_date}")
            else:
                status_disp = "Current"
        else:
            status_disp = f"Probed HTTP {status_code}" if status_code else "Unverified"

        idx_info = idx_statuses.get(s_id, {})
        idx_hash = idx_info.get("file_hash", "")
        local_file_hash = compute_sha256(fpath) if (fpath and fpath.is_file()) else ""

        if s_id in ("bis_tdo", "eu_high_risk_third_countries"):
            idx_hash_disp = "— (Advisory)"
            hash_match_disp = "N/A"
        elif s_id == "os_bulk":
            idx_hash_disp = "— (API)"
            hash_match_disp = "N/A"
        elif not idx_hash:
            idx_hash_disp = "None"
            hash_match_disp = "—"
        else:
            idx_hash_disp = f"`{idx_hash[:12]}...`"
            hash_match_disp = "Y" if (local_file_hash and local_file_hash == idx_hash) else "N"
            if hash_match_disp == "N":
                status_disp = "FAIL: Index hash mismatch"
                anomalies.append(f"{s_id}: Index hash {idx_hash[:12]} != local file hash {local_file_hash[:12]}")

        table_rows.append({
            "source_id": s_id,
            "source_name": fname,
            "publisher_date": pub_date,
            "app_copy_date": app_copy_date,
            "data_age": data_age_str,
            "last_checked": last_checked_str,
            "url_tried": meta["url_tried"],
            "discovered_link": meta["discovered_link"],
            "http_status": status_code,
            "file_read": meta["file_read"],
            "index_built_hash": idx_hash_disp,
            "hash_match": hash_match_disp,
            "status": status_disp,
        })

    return table_rows, anomalies


def format_markdown_table(rows: List[Dict[str, Any]]) -> str:
    lines = [
        "| Source | Publisher Date | App Copy Date | Data Age | Last Checked | Discovered URL / Candidate Link | HTTP | File Read | Index built from hash | Hash match (Y/N) | Status |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| **{r['source_name']}** | {r['publisher_date']} | {r['app_copy_date']} | "
            f"{r['data_age']} | {r['last_checked']} | `{r['discovered_link']}` | "
            f"{r['http_status']} | `{r['file_read']}` | {r['index_built_hash']} | **{r['hash_match']}** | **{r['status']}** |"
        )
    return "\n".join(lines)


def main():
    rows, anomalies = run_live_audit()
    report_md = format_markdown_table(rows)
    print(report_md)
    if anomalies:
        anom_block = "\n\nAnomalies ({}):\n".format(len(anomalies)) + "\n".join(f"  - {a}" for a in anomalies)
        print(anom_block)
        if "--ci" in sys.argv:
            Path("source_watch_report.md").write_text(report_md + anom_block + "\n", encoding="utf-8")
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
