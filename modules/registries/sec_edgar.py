"""SEC EDGAR targeted lookup (Exhibit 21 subsidiaries & Schedule 13D/13G >5% holders)."""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import requests
from followthemoney import model as ftm_model
from followthemoney.proxy import EntityProxy

from modules.ftm.store import deterministic_entity_id

ALLOWED_SEC_DOMAINS = {"data.sec.gov", "www.sec.gov"}
DEFAULT_SEC_USER_AGENT = "ClearanceCheck-SanctionsScreening/1.2.15 (compliance-team@clearancecheck.local)"


class SECEdgarClient:
    """Targeted on-demand SEC EDGAR client following SEC fair-access rules."""

    source_id = "us_sec_edgar"

    def __init__(self, user_agent: str = DEFAULT_SEC_USER_AGENT, min_interval_sec: float = 0.12):
        self.user_agent = user_agent
        self.min_interval_sec = min_interval_sec
        self._last_request_ts = 0.0

    def _validate_url(self, url: str) -> None:
        host = (urlparse(url).hostname or "").lower()
        if host not in ALLOWED_SEC_DOMAINS:
            raise ValueError(f"SEC EDGAR call blocked for non-allowlisted domain: {host}")

    def fetch_submissions_json(self, cik: str, *, session: Optional[requests.Session] = None) -> Dict[str, Any]:
        cik_padded = re.sub(r"\D", "", str(cik or "")).zfill(10)
        url = f"https://data.sec.gov/submissions/CIK{cik_padded}.json"
        self._validate_url(url)
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < self.min_interval_sec:
            time.sleep(self.min_interval_sec - elapsed)
        sess = session or requests.Session()
        resp = sess.get(url, headers={"User-Agent": self.user_agent, "Accept": "application/json"}, timeout=15)
        self._last_request_ts = time.monotonic()
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def parse_exhibit_21_subsidiaries(parent_name: str, text: str) -> List[Dict[str, str]]:
        """Parse Exhibit 21 subsidiary lines (Name | Jurisdiction)."""
        subs: List[Dict[str, str]] = []
        for raw_line in (text or "").splitlines():
            line = raw_line.strip()
            if not line or line.lower().startswith(("subsidiary", "name of subsidiary", "---")):
                continue
            parts = [p.strip() for p in re.split(r"\s{2,}|\t|\|", line) if p.strip()]
            if not parts:
                continue
            sub_name = parts[0]
            jur = parts[1] if len(parts) > 1 else ""
            subs.append({"parent": parent_name, "subsidiary": sub_name, "jurisdiction": jur})
        return subs

    @staticmethod
    def parse_schedule_13_holders(issuer_name: str, records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Filter Schedule 13D/13G beneficial holders (> 5%)."""
        holders: List[Dict[str, Any]] = []
        for r in records:
            pct = float(r.get("percent_of_class") or r.get("share_pct") or 0.0)
            if pct > 5.0 and r.get("holder_name"):
                holders.append(
                    {
                        "issuer": issuer_name,
                        "holder_name": str(r["holder_name"]).strip(),
                        "share_pct": pct,
                        "form_type": str(r.get("form_type") or "13D/13G"),
                        "filing_date": str(r.get("filing_date") or ""),
                    }
                )
        return holders

    def to_ftm_entities(
        self,
        issuer_name: str,
        *,
        subsidiaries: Optional[List[Dict[str, str]]] = None,
        holders: Optional[List[Dict[str, Any]]] = None,
    ) -> List[EntityProxy]:
        out: List[EntityProxy] = []
        iss_id = deterministic_entity_id(self.source_id, issuer_name.lower(), prefix="sec")
        iss = ftm_model.make_entity("Company")
        iss.id = iss_id
        iss.add("name", issuer_name, quiet=True)
        out.append(iss)

        for idx, sub in enumerate(subsidiaries or []):
            sid = deterministic_entity_id(self.source_id, f"sub:{issuer_name}:{sub['subsidiary']}", prefix="sec")
            se = ftm_model.make_entity("Company")
            se.id = sid
            se.add("name", sub["subsidiary"], quiet=True)
            if sub.get("jurisdiction"):
                se.add("jurisdiction", sub["jurisdiction"], quiet=True)
            own = ftm_model.make_entity("Ownership")
            own.id = deterministic_entity_id(self.source_id, f"ex21:{idx}:{issuer_name}:{sub['subsidiary']}", prefix="own")
            own.add("owner", iss_id, quiet=True)
            own.add("asset", sid, quiet=True)
            own.add("role", "Exhibit 21 Subsidiary", quiet=True)
            out.extend([se, own])

        for idx, h in enumerate(holders or []):
            hid = deterministic_entity_id(self.source_id, f"13dg:{h['holder_name']}", prefix="sec")
            he = ftm_model.make_entity("LegalEntity")
            he.id = hid
            he.add("name", h["holder_name"], quiet=True)
            own = ftm_model.make_entity("Ownership")
            own.id = deterministic_entity_id(self.source_id, f"13dg:{idx}:{issuer_name}:{h['holder_name']}", prefix="own")
            own.add("owner", hid, quiet=True)
            own.add("asset", iss_id, quiet=True)
            own.add("percentage", str(h["share_pct"]), quiet=True)
            own.add("role", h.get("form_type", "Schedule 13D/13G"), quiet=True)
            out.extend([he, own])
        return out
