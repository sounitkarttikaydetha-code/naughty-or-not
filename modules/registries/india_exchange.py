"""NSE / BSE Shareholding Pattern (Regulation 31, incl. SBO tables) manual-link & admin-import."""

from __future__ import annotations

import csv
import io
import json
from typing import Any, Dict, List, Optional

from followthemoney import model as ftm_model
from followthemoney.proxy import EntityProxy

from modules.ftm.store import deterministic_entity_id

NSE_CORPORATE_URL = "https://www.nseindia.com/companies-listing/corporate-filings-shareholding-pattern"
BSE_CORPORATE_URL = "https://www.bseindia.com/corporates/ShareholdingPattern.html"


class IndiaExchangeRegistry:
    """NSE/BSE Reg 31 shareholding & SBO handler respecting exchange terms (manual link + admin import)."""

    source_id = "in_nse_bse_reg31"
    automated_scraping_permitted = False

    def __init__(self):
        self.filings: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def get_access_policy() -> Dict[str, Any]:
        return {
            "automated_access_permitted": False,
            "reason": "NSE and BSE terms prohibit automated scraping; use official portal links and admin manual import.",
            "nse_manual_check_url": NSE_CORPORATE_URL,
            "bse_manual_check_url": BSE_CORPORATE_URL,
        }

    def admin_import_reg31_json(
        self,
        company_name: str,
        payload: Dict[str, Any],
        *,
        is_admin: bool = False,
        exchange: str = "NSE",
    ) -> Dict[str, Any]:
        if not is_admin:
            raise PermissionError("Administrator privileges required for NSE/BSE Reg 31 manual import.")
        key = company_name.strip().lower()
        promoters = list(payload.get("promoters") or [])
        sbo_rows = list(payload.get("sbo_table") or payload.get("sbo") or [])
        public_pct = float(payload.get("public_pct") or 0.0)
        promoter_pct = float(payload.get("promoter_pct") or sum(float(p.get("share_pct") or 0.0) for p in promoters))
        rec = {
            "company_name": company_name.strip(),
            "exchange": exchange,
            "quarter_end": str(payload.get("quarter_end") or ""),
            "promoter_pct": promoter_pct,
            "public_pct": public_pct,
            "promoters": promoters,
            "sbo_table": sbo_rows,
        }
        self.filings[key] = rec
        return rec

    def lookup(self, company_name: str) -> Dict[str, Any]:
        rec = self.filings.get((company_name or "").strip().lower())
        if not rec:
            return {"found": False, **self.get_access_policy()}
        return {"found": True, **rec, **self.get_access_policy()}

    def to_ftm_entities(self, company_name: str) -> List[EntityProxy]:
        rec = self.filings.get((company_name or "").strip().lower())
        if not rec:
            return []
        cid = deterministic_entity_id(self.source_id, company_name.lower(), prefix="exch")
        comp = ftm_model.make_entity("Company")
        comp.id = cid
        comp.add("name", rec["company_name"], quiet=True)
        comp.add("country", "IN", quiet=True)
        out: List[EntityProxy] = [comp]
        for idx, row in enumerate(rec["promoters"] + rec["sbo_table"]):
            holder = str(row.get("name") or row.get("sbo_name") or "").strip()
            if not holder:
                continue
            is_person = "person" in str(row.get("entity_type") or "").lower() or "sbo_name" in row
            hid = deterministic_entity_id(self.source_id, f"{company_name}:{holder}", prefix="exch")
            he = ftm_model.make_entity("Person" if is_person else "Company")
            he.id = hid
            he.add("name", holder, quiet=True)
            own = ftm_model.make_entity("Ownership")
            own.id = deterministic_entity_id(self.source_id, f"reg31:{idx}:{company_name}:{holder}", prefix="own")
            own.add("owner", hid, quiet=True)
            own.add("asset", cid, quiet=True)
            if row.get("share_pct") is not None:
                own.add("percentage", str(row["share_pct"]), quiet=True)
            own.add("role", f"Reg 31 ({rec['exchange']})", quiet=True)
            out.extend([he, own])
        return out
