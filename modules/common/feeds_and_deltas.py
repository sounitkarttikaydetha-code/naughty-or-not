"""Official feeds, delta processing, conditional checks, and feed health monitoring (Part C)."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import logging
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

import defusedxml.ElementTree as DefusedET
import requests
import yaml

from modules.common.http_client import is_allowed_https_url, USER_AGENT
from modules.common.resilient_validation import (
    _extract_csv_or_tsv,
    _extract_excel_records,
    _extract_json_records,
    _extract_xml_records,
    _record_fingerprint_map,
    detect_format_by_content,
)
from modules.common.source_manager import check_domain_allowed, log_source_event

logger = logging.getLogger(__name__)


def get_capabilities_path() -> Path:
    base = Path(__file__).resolve().parent.parent.parent
    return base / "config" / "source_capabilities.yaml"


def load_source_capabilities() -> Dict[str, Any]:
    p = get_capabilities_path()
    if not p.is_file():
        return {}
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return data.get("sources", {})


def save_source_capabilities(sources_map: Dict[str, Any]) -> None:
    p = get_capabilities_path()
    p.write_text(
        yaml.safe_dump({"sources": sources_map}, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def update_source_capability(
    source_id: str,
    section: str,
    updates: Dict[str, Any],
    actor: str,
    reason: str,
    is_admin: bool = True,
) -> Tuple[bool, str]:
    """Admin edit to source_capabilities.yaml; every change is logged."""
    if not is_admin:
        log_source_event(source_id, "ADMIN_DENIED", "", "", 0, 0, "", "", f"Non-admin {actor} attempted capability edit")
        return False, "Administrator privileges required."
    if not str(reason or "").strip():
        return False, "A reason is required to update source capabilities."
    caps = load_source_capabilities()
    if source_id not in caps:
        return False, f"Unknown source '{source_id}'."
    entry = caps[source_id].setdefault(section, {})
    if isinstance(entry, dict):
        entry.update(updates)
        entry["last_verified"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    save_source_capabilities(caps)
    log_source_event(
        source_id,
        "CAPABILITY_UPDATED",
        "",
        "",
        0,
        0,
        "",
        "",
        f"Updated {section} by {actor}: {reason.strip()}",
    )
    return True, f"Updated {source_id}.{section}."


def _load_rows_for_delta(path: Path, spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    fmt = detect_format_by_content(path)
    aliases = spec.get("expected", {}).get("field_aliases", {})
    req = spec.get("expected", {}).get("required_columns", []) or spec.get("expected", {}).get("required_elements", [])
    if fmt in ("csv", "tsv"):
        rows, _, _, _ = _extract_csv_or_tsv(
            path.read_text(encoding="utf-8", errors="replace"),
            "\t" if fmt == "tsv" else ",",
            req,
            aliases,
        )
        return rows
    if fmt == "xml":
        rows, _, _, _ = _extract_xml_records(path.read_bytes())
        return rows
    if fmt == "json":
        rows, _, _, _ = _extract_json_records(path.read_bytes())
        return rows
    if fmt == "excel":
        rows, _, _, _ = _extract_excel_records(path)
        return rows
    return []


def compute_source_delta(
    source_id: str,
    prev_file: Path,
    new_file: Path,
    spec: Dict[str, Any],
    label_name: str = "",
) -> Dict[str, Any]:
    """Compute added/removed/amended record counts between prev_file and new_file and log DELTA_COMPUTED."""
    aliases = spec.get("expected", {}).get("field_aliases", {})
    old_rows = _load_rows_for_delta(prev_file, spec) if prev_file.is_file() else []
    new_rows = _load_rows_for_delta(new_file, spec) if new_file.is_file() else []

    old_map = _record_fingerprint_map(old_rows, aliases)
    new_map = _record_fingerprint_map(new_rows, aliases)

    added = len(set(new_map.keys()) - set(old_map.keys()))
    removed = len(set(old_map.keys()) - set(new_map.keys()))
    amended = sum(
        1 for k in (set(old_map.keys()) & set(new_map.keys()))
        if old_map[k] != new_map[k]
    )
    prefix = label_name or source_id
    summary = f"{prefix}: +{added} added, {removed} removed, {amended} amended"
    log_source_event(
        source=source_id,
        event="DELTA_COMPUTED",
        old_url="",
        new_url="",
        count_before=len(old_map),
        count_after=len(new_map),
        hash_before="",
        hash_after="",
        message=summary,
    )
    return {
        "source": source_id,
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "added": added,
        "removed": removed,
        "changed": amended,
        "summary": summary,
    }


def apply_ofac_delta_sequence(
    base_csv_path: Path,
    delta_batches: List[Tuple[int, str]],
    last_seq: int,
    out_csv_path: Path,
) -> Tuple[bool, str, int]:
    """
    Apply continuous OFAC delta CSV batches [(seq_num, csv_text), ...] starting at last_seq + 1.
    Each delta row has action (ADD/UPDATE/REMOVE), ent_num, SDN_Name, SDN_Type, Program.
    If any sequence number is missing/out of order, returns (False, reason, last_seq) to force full download.
    """
    ordered = sorted(delta_batches, key=lambda x: x[0])
    expected_seq = last_seq + 1
    records: Dict[str, List[str]] = {}
    header: List[str] = ["ent_num", "SDN_Name", "SDN_Type", "Program"]

    if base_csv_path.is_file():
        with open(base_csv_path, "r", encoding="utf-8", errors="replace", newline="") as f:
            reader = csv.reader(f)
            first = next(reader, None)
            if first and first[0].strip().lower() == "ent_num":
                header = [c.strip() for c in first]
            elif first:
                records[first[0].strip()] = first
            for row in reader:
                if row and row[0].strip():
                    records[row[0].strip()] = row

    cur_seq = last_seq
    for seq, csv_text in ordered:
        if seq != expected_seq:
            return False, f"Missing delta sequence {expected_seq} (got {seq}); full download required", last_seq
        reader = csv.DictReader(io.StringIO(csv_text))
        for row in reader:
            action = (row.get("action") or "ADD").strip().upper()
            ent = (row.get("ent_num") or "").strip()
            if not ent:
                continue
            if action == "REMOVE":
                records.pop(ent, None)
            else:
                records[ent] = [row.get(col, "") for col in header]
        cur_seq = seq
        expected_seq += 1

    out_csv_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for ent in sorted(records.keys(), key=lambda x: (int(x) if x.isdigit() else 0, x)):
            writer.writerow(records[ent])

    log_source_event("us_ofac", "DELTA_APPLIED", "", "", 0, len(records), "", "", f"Applied OFAC deltas {last_seq + 1}..{cur_seq}")
    return True, f"Applied OFAC delta sequence up to {cur_seq}", cur_seq


def _safe_get_with_allowlist(
    url: str,
    allowed_domains: List[str],
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 15,
) -> requests.Response:
    cur = url
    req_hdrs = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if headers:
        req_hdrs.update(headers)
    for _ in range(6):
        if not is_allowed_https_url(cur, allowed_domains=allowed_domains) or not check_domain_allowed(cur, allowed_domains):
            raise ValueError(f"Domain rejected: {cur} not in allowed_domains {allowed_domains}")
        resp = requests.get(cur, headers=req_hdrs, timeout=timeout, verify=True, allow_redirects=False)
        if resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get("Location", "")
            resp.close()
            cur = urljoin(cur, loc)
            continue
        return resp
    raise ValueError(f"Too many redirects for {url}")


def conditional_check_unchanged(
    url: str,
    allowed_domains: List[str],
    prev_etag: str = "",
    prev_last_modified: str = "",
    prev_section_hash: str = "",
) -> Tuple[bool, Dict[str, str]]:
    """
    Universal lightweight change check:
    - Uses If-None-Match / If-Modified-Since (304 Not Modified -> unchanged)
    - Falls back to section/head+length hash when headers are absent.
    Returns (is_unchanged, new_metadata).
    """
    hdrs: Dict[str, str] = {}
    if prev_etag:
        hdrs["If-None-Match"] = prev_etag
    if prev_last_modified:
        hdrs["If-Modified-Since"] = prev_last_modified

    resp = _safe_get_with_allowlist(url, allowed_domains, headers=hdrs, timeout=15)
    if resp.status_code == 304:
        return True, {"etag": prev_etag, "last_modified": prev_last_modified, "section_hash": prev_section_hash}

    resp.raise_for_status()
    new_etag = resp.headers.get("ETag", "")
    new_lm = resp.headers.get("Last-Modified", "")
    sample = resp.content[:8192] + str(len(resp.content)).encode("utf-8")
    new_hash = hashlib.sha256(sample).hexdigest()

    unchanged = False
    if prev_etag and new_etag and prev_etag == new_etag:
        unchanged = True
    elif prev_last_modified and new_lm and prev_last_modified == new_lm:
        unchanged = True
    elif prev_section_hash and new_hash == prev_section_hash:
        unchanged = True

    return unchanged, {"etag": new_etag, "last_modified": new_lm, "section_hash": new_hash}


def _parse_item_date(raw: str) -> Optional[datetime]:
    if not raw:
        return None
    txt = raw.strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z"):
        try:
            dt = datetime.strptime(txt, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    m = re.search(r"(20\d{2}-\d{2}-\d{2})", txt)
    if m:
        return datetime.strptime(m.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return None


def poll_confirmed_alert_feed(
    source_id: str,
    cap_entry: Dict[str, Any],
    last_seen_date: str,
    allowed_domains: List[str],
) -> Tuple[bool, str, str, str]:
    """
    Poll an alert feed ONLY if status == 'confirmed'.
    Returns (should_refresh, latest_date_str, title, item_url).
    """
    feed = cap_entry.get("alert_feed") or {}
    if feed.get("status") != "confirmed" or not feed.get("url"):
        return False, last_seen_date, "", ""

    feed_url = str(feed["url"])
    resp = _safe_get_with_allowlist(feed_url, allowed_domains, timeout=15)
    resp.raise_for_status()

    keywords = [k.lower() for k in feed.get("filter_keywords", [])]
    last_dt = _parse_item_date(last_seen_date)

    items: List[Tuple[str, str, str]] = []  # (date_str, title, link)
    ctype = (resp.headers.get("Content-Type") or "").lower()
    if "json" in ctype or resp.text.lstrip().startswith("{"):
        j = json.loads(resp.text)
        for doc in j.get("results", []):
            items.append((str(doc.get("publication_date", "")), str(doc.get("title", "")), str(doc.get("html_url", ""))))
    else:
        root = DefusedET.fromstring(resp.content)
        # RSS <item>
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            pub = (it.findtext("pubDate") or "").strip()
            link = (it.findtext("link") or "").strip()
            items.append((pub, title, link))
        # Atom <entry>
        ns_atom = "{http://www.w3.org/2005/Atom}"
        for ent in root.iter(f"{ns_atom}entry"):
            title = (ent.findtext(f"{ns_atom}title") or "").strip()
            upd = (ent.findtext(f"{ns_atom}updated") or ent.findtext(f"{ns_atom}published") or "").strip()
            link_el = ent.find(f"{ns_atom}link")
            link = link_el.attrib.get("href", "") if link_el is not None else ""
            items.append((upd, title, link))

    for d_str, title, link in items:
        if keywords and not any(kw in title.lower() for kw in keywords):
            continue
        dt = _parse_item_date(d_str)
        if dt is None:
            continue
        norm_d = dt.strftime("%Y-%m-%d")
        if last_dt is None or dt > last_dt:
            log_source_event(
                source_id,
                "FEED_TRIGGERED_REFRESH",
                "",
                link or feed_url,
                0,
                0,
                "",
                "",
                f"refresh triggered by {source_id} feed item of {norm_d}: {title}",
            )
            return True, norm_d, title, link

    return False, last_seen_date, "", ""


def check_feed_health(
    source_id: str,
    feed_last_item_date: str,
    page_changed_date: str,
    silence_threshold_days: int = 30,
) -> Tuple[bool, str]:
    """
    If a feed stays silent longer than threshold while change detection shows the source changed,
    flag 'feed may be retired or broken: review' and log for administrators.
    """
    f_dt = _parse_item_date(feed_last_item_date)
    p_dt = _parse_item_date(page_changed_date)
    if f_dt and p_dt:
        gap_days = (p_dt - f_dt).total_seconds() / 86400.0
        if gap_days > silence_threshold_days:
            msg = f"feed may be retired or broken: review (feed silent {int(gap_days)} days while source changed)"
            log_source_event(source_id, "FEED_HEALTH_REVIEW", "", "", 0, 0, "", "", msg)
            return True, msg
    return False, "Feed healthy"
