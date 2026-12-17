"""MCA Company Master Data (data.gov.in / NDSAP) bulk offline loader and CIN verifier."""

from __future__ import annotations

from collections import Counter
import csv
from datetime import datetime, timezone
import io
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
import zipfile

from followthemoney import model as ftm_model
from followthemoney.proxy import EntityProxy

from modules.ftm.store import deterministic_entity_id

MCA_MASTER_DATA_URL = "https://www.mca.gov.in/mcafoportal/viewCompanyMasterData.do"
CIN_RE = re.compile(r"^[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}$", re.IGNORECASE)
LLPIN_RE = re.compile(r"^[A-Z]{3}-\d{4}$", re.IGNORECASE)

_ABNORMAL_STATUSES = {
    "strike off",
    "struck off",
    "under liquidation",
    "dormant",
    "amalgamated",
    "dissolved",
    "converted to llp",
}


def _parse_date(val: str) -> Optional[datetime]:
    s = (val or "").strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d-%b-%Y"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _parse_float(val: Any) -> float:
    try:
        return float(str(val or "0").replace(",", "").strip() or 0.0)
    except ValueError:
        return 0.0


class MCARegistry:
    """Offline bulk index for MCA Company Master Data (NDSAP / Government Open Data Licence)."""

    source_id = "in_mca_master"
    licence = "NDSAP / Government Open Data Licence - India"

    def __init__(self, as_of_date: Optional[str] = None):
        self.as_of_date = as_of_date or "Not stated"
        self.by_cin: Dict[str, Dict[str, Any]] = {}
        self.by_name: Dict[str, List[Dict[str, Any]]] = {}
        self.address_counts: Counter = Counter()

    def load_csv_text(self, text: str, as_of_date: Optional[str] = None) -> int:
        if as_of_date:
            self.as_of_date = as_of_date
        reader = csv.DictReader(io.StringIO(text))
        count = 0
        for row in reader:
            norm = {str(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            cin = (
                norm.get("cin")
                or norm.get("corporate_identification_number")
                or norm.get("llpin")
                or ""
            ).upper()
            name = (
                norm.get("companyname")
                or norm.get("company_name")
                or norm.get("name")
                or ""
            )
            if not cin and not name:
                continue
            status = (
                norm.get("companystatus")
                or norm.get("company_status")
                or norm.get("status")
                or "Unknown"
            )
            inc_date = (
                norm.get("dateofregistration")
                or norm.get("date_of_incorporation")
                or norm.get("incorporation_date")
                or ""
            )
            paid_up = _parse_float(
                norm.get("paidupcapital")
                or norm.get("paid_up_capital")
                or norm.get("paidup_capital")
            )
            addr = (
                norm.get("registered_office_address")
                or norm.get("registered_address")
                or norm.get("address")
                or ""
            )
            rec = {
                "cin": cin,
                "name": name,
                "status": status,
                "incorporation_date": inc_date,
                "paid_up_capital_inr": paid_up,
                "registered_address": addr,
                "roc": norm.get("roc") or norm.get("registrar_of_companies") or "",
                "as_of_date": self.as_of_date,
            }
            if cin:
                self.by_cin[cin] = rec
            if name:
                self.by_name.setdefault(re.sub(r"\s+", " ", name.lower()), []).append(rec)
            if addr:
                self.address_counts[re.sub(r"\s+", " ", addr.lower())] += 1
            count += 1
        return count

    def load_file(self, path: Path, as_of_date: Optional[str] = None) -> int:
        p = Path(path)
        if not p.is_file():
            return 0
        if p.suffix.lower() == ".zip":
            total = 0
            with zipfile.ZipFile(p) as zf:
                for member in zf.namelist():
                    if member.lower().endswith(".csv"):
                        total += self.load_csv_text(zf.read(member).decode("utf-8", errors="ignore"), as_of_date=as_of_date)
            return total
        return self.load_csv_text(p.read_text(encoding="utf-8", errors="ignore"), as_of_date=as_of_date)

    def verify_cin(self, cin_or_reg: str, *, reference_date: Optional[datetime] = None) -> Dict[str, Any]:
        """Verify an Indian CIN against loaded MCA bulk data and compute shell indicators."""
        cin = (cin_or_reg or "").strip().upper()
        rec = self.by_cin.get(cin)
        if not rec:
            return {
                "found": False,
                "cin": cin,
                "status": "NOT_FOUND",
                "as_of_label": f"as of {self.as_of_date}",
                "shell_indicators": [],
                "flags": ["Declared Indian registration/CIN not found in MCA master data"] if cin else [],
                "directors_note": "Directors are not in bulk data; check MCA Master Data manually.",
                "manual_check_url": MCA_MASTER_DATA_URL,
            }

        flags: List[str] = []
        status_low = rec["status"].strip().lower()
        if any(ab in status_low for ab in _ABNORMAL_STATUSES):
            flags.append(f"MCA status is '{rec['status']}' (as of {self.as_of_date})")

        shells: List[str] = []
        ref_dt = reference_date or datetime.now(timezone.utc)
        inc_dt = _parse_date(rec["incorporation_date"])
        if inc_dt is not None and (ref_dt - inc_dt).days < 365:
            shells.append("Incorporated < 12 months")
        if 0.0 <= rec["paid_up_capital_inr"] <= 100000.0:
            shells.append(f"Very low paid-up capital (INR {rec['paid_up_capital_inr']:,.0f})")
        addr_key = re.sub(r"\s+", " ", rec["registered_address"].lower()) if rec["registered_address"] else ""
        addr_co_count = self.address_counts.get(addr_key, 0)
        if addr_key and addr_co_count >= 5:
            shells.append(f"High address density ({addr_co_count} companies at registered address)")

        return {
            "found": True,
            "cin": cin,
            "name": rec["name"],
            "status": rec["status"],
            "incorporation_date": rec["incorporation_date"],
            "paid_up_capital_inr": rec["paid_up_capital_inr"],
            "registered_address": rec["registered_address"],
            "as_of_label": f"as of {self.as_of_date}",
            "shell_indicators": shells,
            "flags": flags,
            "directors_note": "Directors are not in bulk data; check MCA Master Data manually.",
            "manual_check_url": MCA_MASTER_DATA_URL,
        }

    def to_ftm_entities(self, cin_or_reg: str) -> List[EntityProxy]:
        res = self.verify_cin(cin_or_reg)
        if not res["found"]:
            return []
        eid = deterministic_entity_id(self.source_id, res["cin"], prefix="mca")
        comp = ftm_model.make_entity("Company")
        comp.id = eid
        comp.add("name", res["name"], quiet=True)
        comp.add("registrationNumber", res["cin"], quiet=True)
        comp.add("incorporationDate", res["incorporation_date"], quiet=True)
        comp.add("status", res["status"], quiet=True)
        comp.add("country", "IN", quiet=True)
        if res["registered_address"]:
            comp.add("address", res["registered_address"], quiet=True)

        ident = ftm_model.make_entity("Identification")
        ident.id = deterministic_entity_id(self.source_id, f"{res['cin']}:cin", prefix="id")
        ident.add("holder", eid, quiet=True)
        ident.add("number", res["cin"], quiet=True)
        ident.add("type", "CIN", quiet=True)
        ident.add("authority", "Ministry of Corporate Affairs (India)", quiet=True)
        return [comp, ident]
