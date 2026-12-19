"""Offline local registry cache loader (GLEIF Golden Copy, MCA, Open Ownership / BODS).

Reads bulk files ONLY from local disk (never makes network calls):
  1. %LOCALAPPDATA%\\ClearanceCheck\\lists\\registries\\
  2. <repo>/data/registries/

When no local registry files are present, lookups return [] in <1 ms with no
cold-import penalty (followthemoney/GLEIFRegistry is imported only if files exist).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from modules.common.paths import get_app_data_dir

logger = logging.getLogger(__name__)

GLEIF_RELATION_DISCLAIMER = "accounting parent (GLEIF), not ownership percentage or UBO"
GLEIF_API_BASE = "https://api.gleif.org/api/v1/lei-records"
GLEIF_ALLOWED_HOSTS = (
    "api.gleif.org",
    "leidata.gleif.org",
    "leidata-preview.gleif.org",
    "goldencopy.gleif.org",
)

_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def get_default_registry_dirs() -> List[Path]:
    """Return ordered offline registry folders to check."""
    repo_reg = Path(__file__).resolve().parent.parent.parent / "data" / "registries"
    app_reg = get_app_data_dir() / "lists" / "registries"
    return [app_reg, repo_reg]


def _folder_signature(folder: Path) -> float:
    if not folder.is_dir():
        return -1.0
    mtimes = [p.stat().st_mtime for p in folder.iterdir() if p.is_file()]
    return max(mtimes) if mtimes else 0.0


def _load_folder(folder: Path) -> Dict[str, Any]:
    """Load GLEIF, BODS, and MCA offline files from one directory."""
    state: Dict[str, Any] = {
        "gleif": None,
        "bods_by_subject": {},
        "mca_by_name": {},
        "has_any": False,
    }
    if not folder.is_dir():
        return state

    files = sorted(p for p in folder.iterdir() if p.is_file())
    if not files:
        return state

    gleif_l1 = [p for p in files if p.name.lower().startswith("gleif") and "l2" not in p.name.lower() and p.suffix.lower() in (".json", ".csv")]
    gleif_l2 = [p for p in files if p.name.lower().startswith("gleif") and "l2" in p.name.lower() and p.suffix.lower() == ".json"]
    bods_files = [p for p in files if p.name.lower().startswith("bods") and p.suffix.lower() in (".json", ".jsonl")]
    mca_files = [p for p in files if p.name.lower().startswith("mca") and p.suffix.lower() == ".json"]

    # 1. GLEIF Level 1 + Level 2 (lazy import so empty folders incur zero import cost)
    if gleif_l1 or gleif_l2:
        try:
            from modules.registries.gleif import GLEIFRegistry
            reg = GLEIFRegistry()
            for p in gleif_l1:
                if p.suffix.lower() == ".json":
                    reg.load_l1_json(json.loads(p.read_text(encoding="utf-8", errors="ignore")))
                else:
                    reg.load_l1_csv_text(p.read_text(encoding="utf-8", errors="ignore"))
            for p in gleif_l2:
                reg.load_l2_json(json.loads(p.read_text(encoding="utf-8", errors="ignore")))
            state["gleif"] = reg
            state["has_any"] = True
        except Exception as exc:
            logger.debug("Failed loading GLEIF offline files from %s: %s", folder, exc)

    # 2. Open Ownership / BODS (simple ownershipOrControlStatement index)
    if bods_files:
        bods_idx: Dict[str, List[Dict[str, Any]]] = {}
        for p in bods_files:
            try:
                if p.suffix.lower() == ".jsonl":
                    stmts = [json.loads(ln) for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
                else:
                    raw = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
                    stmts = raw if isinstance(raw, list) else raw.get("statements", [])
                for st in stmts:
                    if not isinstance(st, dict):
                        continue
                    subj = str((st.get("subject") or {}).get("name") or st.get("subject_name") or "").strip()
                    owner = str((st.get("interestedParty") or {}).get("name") or st.get("owner_name") or "").strip()
                    if not subj or not owner:
                        continue
                    bods_idx.setdefault(subj.lower(), []).append({
                        "owner": owner,
                        "relationship": str(st.get("relationship") or "Beneficial owner / control (Open Ownership)"),
                        "source": "Open Ownership (BODS local cache)",
                        "date": str(st.get("statementDate") or st.get("date") or "Date not stated"),
                        "verification": "From open data (unverified)",
                    })
            except Exception as exc:
                logger.debug("Failed loading BODS file %s: %s", p, exc)
        if bods_idx:
            state["bods_by_subject"] = bods_idx
            state["has_any"] = True

    # 3. MCA local JSON records (if provided)
    if mca_files:
        mca_idx: Dict[str, List[Dict[str, Any]]] = {}
        for p in mca_files:
            try:
                raw = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
                recs = raw if isinstance(raw, list) else raw.get("records", [])
                for rec in recs:
                    if not isinstance(rec, dict):
                        continue
                    nm = str(rec.get("company_name") or rec.get("name") or "").strip()
                    parent = str(rec.get("parent_name") or rec.get("holding_company") or "").strip()
                    if nm and parent:
                        mca_idx.setdefault(nm.lower(), []).append({
                            "owner": parent,
                            "relationship": str(rec.get("relationship") or "Holding / parent company (MCA)"),
                            "source": "MCA local cache",
                            "date": str(rec.get("as_of_date") or "Date not stated"),
                            "verification": "Registry record (unverified)",
                        })
            except Exception as exc:
                logger.debug("Failed loading MCA file %s: %s", p, exc)
        if mca_idx:
            state["mca_by_name"] = mca_idx
            state["has_any"] = True

    return state


def _get_cached_state(folder: Path) -> Dict[str, Any]:
    key = str(folder.resolve())
    sig = _folder_signature(folder)
    cached = _CACHE.get(key)
    if cached and cached[0] == sig:
        return cached[1]
    loaded = _load_folder(folder)
    _CACHE[key] = (sig, loaded)
    return loaded


def clear_registry_cache() -> None:
    _CACHE.clear()


def lookup_registry_relationships(
    entity_name: str,
    registry_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Return offline GLEIF, BODS, and MCA parent/owner rows for entity_name.

    Strictly offline; returns [] quickly when no local registry files exist.
    """
    q = (entity_name or "").strip()
    if not q:
        return []
    q_low = q.lower()
    dirs = [registry_dir] if registry_dir is not None else get_default_registry_dirs()

    out: List[Dict[str, Any]] = []
    seen = set()

    for d in dirs:
        if d is None:
            continue
        state = _get_cached_state(d)
        if not state.get("has_any"):
            continue

        # GLEIF direct & ultimate accounting parents
        gleif = state.get("gleif")
        if gleif is not None:
            info = gleif.lookup(q)
            if info.get("found"):
                for role_key, role_label in (
                    ("direct_parent", f"Direct {GLEIF_RELATION_DISCLAIMER}"),
                    ("ultimate_parent", f"Ultimate {GLEIF_RELATION_DISCLAIMER}"),
                ):
                    par = info.get(role_key)
                    if par and par.get("legal_name"):
                        pname = str(par["legal_name"]).strip()
                        k = (pname.lower(), role_key)
                        if k not in seen:
                            seen.add(k)
                            out.append({
                                "owner": pname,
                                "relationship": role_label,
                                "source": "GLEIF Golden Copy (local cache)",
                                "date": "Cached snapshot",
                                "verification": "From GLEIF — accounting parent, not ownership %",
                            })

        # Open Ownership / BODS
        for row in state.get("bods_by_subject", {}).get(q_low, []):
            k = (row["owner"].lower(), "bods")
            if k not in seen:
                seen.add(k)
                out.append(row)

        # MCA local cache
        for row in state.get("mca_by_name", {}).get(q_low, []):
            k = (row["owner"].lower(), "mca")
            if k not in seen:
                seen.add(k)
                out.append(row)

    return out


def _is_allowed_gleif_url(url: str) -> bool:
    from urllib.parse import urlparse
    parsed = urlparse(str(url or ""))
    return parsed.scheme == "https" and (parsed.hostname or "").lower() in GLEIF_ALLOWED_HOSTS


def _merge_json_list(path: Path, key_field: str, new_items: List[Dict[str, Any]]) -> None:
    """Atomically merge records into a local JSON list file by key_field."""
    existing: List[Dict[str, Any]] = []
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(loaded, list):
                existing = loaded
        except (OSError, ValueError):
            existing = []
    by_key: Dict[str, Dict[str, Any]] = {}
    for item in existing:
        if isinstance(item, dict):
            k = str(item.get(key_field) or "")
            if k:
                by_key[k] = item
    for item in new_items:
        k = str(item.get(key_field) or "")
        if k:
            by_key[k] = item
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(list(by_key.values()), indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def fetch_gleif_record_to_cache(
    entity_name: str,
    registry_dir: Optional[Path] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Explicitly fetch an entity's LEI and accounting parents from GLEIF (CC0) and cache locally.

    Called ONLY on explicit user/admin action (never during offline screening).
    All future lookups for this entity read the saved local cache offline.
    """
    import requests

    q = (entity_name or "").strip()
    if not q:
        return {"ok": False, "error": "Please enter a company name first.", "edges": []}

    target_dir = registry_dir or get_default_registry_dirs()[0]
    try:
        resp = requests.get(
            GLEIF_API_BASE,
            params={"filter[fulltext]": q, "page[size]": 3},
            headers={"Accept": "application/vnd.api+json", "User-Agent": "Niti/1.2.17 (+compliance)"},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return {"ok": False, "error": f"GLEIF returned status {resp.status_code}.", "edges": []}
        data = (resp.json() or {}).get("data") or []
    except Exception as exc:
        logger.debug("GLEIF fetch failed for %s: %s", q, exc)
        return {"ok": False, "error": "Could not reach GLEIF right now. Try again when online.", "edges": []}

    if not data:
        return {"ok": True, "found": False, "message": f"No GLEIF record found for '{q}'.", "edges": []}

    item = data[0]
    lei = str(item.get("id") or "").strip().upper()
    attrs = item.get("attributes") or {}
    ent = attrs.get("entity") or {}
    legal_name = str((ent.get("legalName") or {}).get("name") or q).strip()
    jur = str(ent.get("jurisdiction") or "").strip()
    status = str(ent.get("status") or "").strip()

    l1_new: List[Dict[str, Any]] = [
        {"lei": lei, "legal_name": legal_name, "jurisdiction": jur, "status": status},
    ]
    # Also store the searched display name alias entry pointing to same LEI so offline lookup hits
    if q.lower() != legal_name.lower():
        l1_new.append({"lei": lei, "legal_name": q, "jurisdiction": jur, "status": status})

    l2_new: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    rels = item.get("relationships") or {}

    for rel_key, rel_type, rel_label in (
        ("direct-parent", "IS_DIRECTLY_CONSOLIDATED_BY", f"Direct {GLEIF_RELATION_DISCLAIMER}"),
        ("ultimate-parent", "IS_ULTIMATELY_CONSOLIDATED_BY", f"Ultimate {GLEIF_RELATION_DISCLAIMER}"),
    ):
        rel_obj = rels.get(rel_key) or {}
        links = rel_obj.get("links") or {}
        related_url = links.get("lei-record") or links.get("related") or ""
        if not related_url or not _is_allowed_gleif_url(related_url):
            continue
        try:
            pr = requests.get(
                related_url,
                headers={"Accept": "application/vnd.api+json", "User-Agent": "Niti/1.2.17 (+compliance)"},
                timeout=timeout,
            )
            if pr.status_code != 200:
                continue
            p_data = (pr.json() or {}).get("data") or {}
            if not isinstance(p_data, dict) or not p_data.get("id"):
                continue
            p_lei = str(p_data["id"]).strip().upper()
            p_ent = ((p_data.get("attributes") or {}).get("entity")) or {}
            p_name = str((p_ent.get("legalName") or {}).get("name") or p_lei).strip()
            p_jur = str(p_ent.get("jurisdiction") or "").strip()
            p_status = str(p_ent.get("status") or "").strip()
            l1_new.append({"lei": p_lei, "legal_name": p_name, "jurisdiction": p_jur, "status": p_status})
            l2_new.append({"child_lei": lei, "parent_lei": p_lei, "relationship_type": rel_type})
            edges.append({
                "from": p_name,
                "to": q,
                "edge_type": "linked",
                "label": rel_label,
                "source_quality": f"GLEIF Golden Copy (LEI {p_lei})",
                "entity_type": "company",
            })
        except Exception as exc:
            logger.debug("GLEIF parent fetch failed (%s): %s", rel_key, exc)

    _merge_json_list(target_dir / "gleif_l1.json", "lei", l1_new)
    if l2_new:
        _merge_json_list(target_dir / "gleif_l2.json", "child_lei", l2_new)
    clear_registry_cache()

    return {
        "ok": True,
        "found": True,
        "lei": lei,
        "legal_name": legal_name,
        "edges": edges,
        "cache_dir": str(target_dir),
        "message": (
            f"Fetched LEI {lei} ({legal_name}) and {len(edges)} accounting parent link(s) from GLEIF. Saved offline."
            if edges
            else f"Fetched LEI {lei} ({legal_name}) from GLEIF. No public accounting parent records were listed."
        ),
    }


OWNERSHIP_SOURCES_YAML = Path(__file__).resolve().parent.parent.parent / "config" / "ownership_sources.yaml"


def load_ownership_sources_config() -> List[Dict[str, Any]]:
    """Load ownership registry sources config (parity with config/sources.yaml)."""
    if not OWNERSHIP_SOURCES_YAML.is_file():
        return []
    try:
        import yaml
        data = yaml.safe_load(OWNERSHIP_SOURCES_YAML.read_text(encoding="utf-8")) or {}
        return list(data.get("sources") or [])
    except Exception as exc:
        logger.debug("Failed reading ownership_sources.yaml: %s", exc)
        return []


def _is_allowed_host(url: str, allowed_hosts: Tuple[str, ...]) -> bool:
    from urllib.parse import urlparse
    parsed = urlparse(str(url or ""))
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and any(host == h or host.endswith("." + h) for h in allowed_hosts)


def get_ownership_sources_status(registry_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Return friendly status row for every configured ownership registry source."""
    dirs = [registry_dir] if registry_dir is not None else get_default_registry_dirs()
    all_files: List[Path] = []
    for d in dirs:
        if d is not None and d.is_dir():
            all_files.extend(p for p in d.iterdir() if p.is_file())

    prefix_map = {
        "gleif_golden_copy": "gleif",
        "open_ownership_bods": "bods",
        "in_mca_master": "mca",
        "us_sec_edgar": "sec",
        "in_sebi_debarred": "sebi",
        "in_nse_reg31": "nse",
        "in_bse_reg31": "bse",
    }
    mode_labels = {
        "direct_api_and_bulk": "Fetch button or bulk file",
        "direct_api": "Fetch button",
        "bulk_download": "Bulk file download",
        "api_key_or_manual_snapshot": "data.gov.in API key or CSV snapshot",
        "manual_snapshot": "Manual snapshot",
    }

    rows: List[Dict[str, Any]] = []
    for src in load_ownership_sources_config():
        sid = str(src.get("id") or "")
        pref = prefix_map.get(sid, sid)
        matched = [p for p in all_files if p.name.lower().startswith(pref)]
        if matched:
            newest = max(matched, key=lambda p: p.stat().st_mtime)
            from datetime import datetime, timezone
            dt = datetime.fromtimestamp(newest.stat().st_mtime, tz=timezone.utc).strftime("%d %b %Y")
            status = f"Cached locally ({len(matched)} file(s), updated {dt})"
        else:
            status = "Not downloaded yet"
        rows.append({
            "id": sid,
            "name": str(src.get("name") or sid),
            "status": status,
            "fetch_mode": mode_labels.get(str(src.get("fetch_mode") or ""), "Manual snapshot"),
            "landing_page": str(src.get("landing_page") or ""),
            "licence": str(src.get("licence") or ""),
            "disclaimer": str(src.get("disclaimer") or ""),
        })
    return rows


def fetch_sec_edgar_to_cache(
    entity_name: str,
    registry_dir: Optional[Path] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Fetch a US-listed company's CIK and basic filing info from SEC EDGAR (public domain)."""
    import requests

    q = (entity_name or "").strip()
    if not q:
        return {"ok": False, "error": "Please enter a company name first."}

    target_dir = registry_dir or get_default_registry_dirs()[0]
    sec_hosts = ("sec.gov", "www.sec.gov", "data.sec.gov")
    tickers_url = "https://www.sec.gov/files/company_tickers.json"
    if not _is_allowed_host(tickers_url, sec_hosts):
        return {"ok": False, "error": "SEC EDGAR URL blocked by allow-list."}

    try:
        resp = requests.get(
            tickers_url,
            headers={"User-Agent": "Niti/1.2.17 (compliance@local)"},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return {"ok": False, "error": f"SEC EDGAR returned status {resp.status_code}."}
        raw = resp.json() or {}
    except Exception as exc:
        logger.debug("SEC EDGAR fetch failed: %s", exc)
        return {"ok": False, "error": "Could not reach SEC EDGAR right now."}

    q_low = q.lower()
    match = None
    for entry in raw.values():
        if isinstance(entry, dict) and q_low in str(entry.get("title") or "").lower():
            match = entry
            break
    if not match:
        return {"ok": True, "found": False, "message": f"No US SEC-listed company matched '{q}'."}

    cik = str(match.get("cik_str") or "").zfill(10)
    title = str(match.get("title") or q)
    ticker = str(match.get("ticker") or "")
    _merge_json_list(
        target_dir / "sec_edgar.json",
        "cik",
        [{"cik": cik, "company_name": title, "ticker": ticker, "search_query": q}],
    )
    clear_registry_cache()
    return {
        "ok": True,
        "found": True,
        "cik": cik,
        "company_name": title,
        "message": f"Saved SEC EDGAR record: {title} (CIK {cik}" + (f", ticker {ticker}" if ticker else "") + ").",
    }


def fetch_mca_from_datagov(
    query_or_cin: str,
    registry_dir: Optional[Path] = None,
    resource_id: Optional[str] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Query India MCA Company Master Data via data.gov.in API if DATA_GOV_IN_API_KEY is set.

    Catalog: https://www.data.gov.in/catalog/company-master-data
    Never scrapes mca.gov.in directly (portal enforces login/anti-bot controls).
    """
    import os
    import requests

    api_key = os.getenv("DATA_GOV_IN_API_KEY", "").strip()
    catalog_url = "https://www.data.gov.in/catalog/company-master-data"
    if not api_key:
        return {
            "ok": True,
            "found": False,
            "catalog_url": catalog_url,
            "message": (
                "No data.gov.in API key is configured. Download the state-wise CSV snapshot from "
                "https://www.data.gov.in/catalog/company-master-data and place it in "
                f"{registry_dir or get_default_registry_dirs()[0]} (or set DATA_GOV_IN_API_KEY)."
            ),
        }

    res_id = (resource_id or os.getenv("DATA_GOV_IN_MCA_RESOURCE_ID", "")).strip()
    if not res_id:
        return {
            "ok": True,
            "found": False,
            "catalog_url": catalog_url,
            "message": (
                "Set DATA_GOV_IN_MCA_RESOURCE_ID to a state dataset resource ID from "
                "https://www.data.gov.in/catalog/company-master-data to query the API directly."
            ),
        }

    url = f"https://api.data.gov.in/resource/{res_id}"
    if not _is_allowed_host(url, ("api.data.gov.in",)):
        return {"ok": False, "error": "data.gov.in URL blocked by allow-list."}

    try:
        resp = requests.get(
            url,
            params={"api-key": api_key, "format": "json", "limit": 10},
            headers={"User-Agent": "Niti/1.2.17 (+compliance)"},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return {"ok": False, "error": f"data.gov.in returned status {resp.status_code}."}
        recs = (resp.json() or {}).get("records") or []
    except Exception as exc:
        logger.debug("data.gov.in MCA fetch failed: %s", exc)
        return {"ok": False, "error": "Could not reach data.gov.in right now."}

    target_dir = registry_dir or get_default_registry_dirs()[0]
    norm = []
    q_low = (query_or_cin or "").strip().lower()
    for r in recs:
        if not isinstance(r, dict):
            continue
        blob = json.dumps(r).lower()
        if q_low and q_low not in blob:
            continue
        nm = str(r.get("company_name") or r.get("CompanyName") or "").strip()
        cin = str(r.get("cin") or r.get("CIN") or "").strip()
        if nm or cin:
            norm.append({"cin": cin or nm, "company_name": nm, "raw": r})
    if norm:
        _merge_json_list(target_dir / "mca_datagov.json", "cin", norm)
        clear_registry_cache()
    return {
        "ok": True,
        "found": bool(norm),
        "count": len(norm),
        "message": (
            f"Saved {len(norm)} MCA record(s) from data.gov.in to offline cache."
            if norm
            else "No matching MCA record found in the selected data.gov.in resource."
        ),
    }
