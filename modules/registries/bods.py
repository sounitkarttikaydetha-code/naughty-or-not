"""Open Ownership BODS bulk loader (licence-gated per underlying dataset)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from followthemoney import model as ftm_model
from followthemoney.proxy import EntityProxy

from modules.ftm.store import deterministic_entity_id

logger = logging.getLogger(__name__)

OPEN_BODS_LICENCES: Set[str] = {
    "CC0",
    "CC0-1.0",
    "OGL-UK-3.0",
    "OGL-UK",
    "CC-BY-4.0",
    "PDDL-1.0",
    "ODC-BY-1.0",
}


class BODSRegistry:
    """Offline Open Ownership BODS parser with per-dataset open-licence verification."""

    source_id = "open_ownership_bods"

    def __init__(self, allowed_licences: Optional[Set[str]] = None):
        self.allowed_licences = {x.upper() for x in (allowed_licences or OPEN_BODS_LICENCES)}
        self.entities: Dict[str, Dict[str, Any]] = {}
        self.persons: Dict[str, Dict[str, Any]] = {}
        self.ownerships: List[Dict[str, Any]] = []
        self.skipped_datasets: List[str] = []

    def load_statements(self, statements: List[Dict[str, Any]]) -> int:
        loaded = 0
        for st in statements:
            pub = st.get("publicationDetails") or {}
            bods_lic = str(st.get("license") or pub.get("license") or pub.get("licence") or "").strip()
            ds_name = str(pub.get("publisher", {}).get("name") or st.get("dataset") or "unknown")
            if bods_lic and bods_lic.upper() not in self.allowed_licences:
                if ds_name not in self.skipped_datasets:
                    self.skipped_datasets.append(ds_name)
                    logger.warning("Skipping non-open BODS dataset %s (licence=%s)", ds_name, bods_lic)
                continue

            stype = st.get("statementType")
            sid = str(st.get("statementID") or "")
            if stype == "entityStatement":
                self.entities[sid] = {
                    "statement_id": sid,
                    "name": st.get("name") or "",
                    "jurisdiction": (st.get("incorporatedInJurisdiction") or {}).get("code", ""),
                    "identifiers": st.get("identifiers") or [],
                    "dataset": ds_name,
                }
                loaded += 1
            elif stype == "personStatement":
                names = st.get("names") or []
                full_name = names[0].get("fullName") if names and isinstance(names[0], dict) else (st.get("name") or "")
                self.persons[sid] = {
                    "statement_id": sid,
                    "name": full_name,
                    "nationalities": [n.get("code", "") for n in (st.get("nationalities") or []) if isinstance(n, dict)],
                    "birth_date": st.get("birthDate") or "",
                    "dataset": ds_name,
                }
                loaded += 1
            elif stype == "ownershipOrControlStatement":
                subj = (st.get("subject") or {}).get("describedByEntityStatement") or ""
                ip = st.get("interestedParty") or {}
                owner_id = ip.get("describedByPersonStatement") or ip.get("describedByEntityStatement") or ""
                is_person = bool(ip.get("describedByPersonStatement"))
                share_exact = None
                for intr in st.get("interests") or []:
                    sh = intr.get("share") or {}
                    if sh.get("exact") is not None:
                        share_exact = float(sh["exact"])
                        break
                    if sh.get("minimum") is not None and sh.get("maximum") is not None:
                        share_exact = (float(sh["minimum"]) + float(sh["maximum"])) / 2.0
                        break
                self.ownerships.append(
                    {
                        "statement_id": sid,
                        "subject_id": subj,
                        "owner_id": owner_id,
                        "is_natural_person": is_person,
                        "share_pct": share_exact,
                        "dataset": ds_name,
                    }
                )
                loaded += 1
        return loaded

    def get_beneficial_owners(self, entity_name: str) -> List[Dict[str, Any]]:
        norm = (entity_name or "").strip().lower()
        target_ids = [sid for sid, e in self.entities.items() if (e.get("name") or "").strip().lower() == norm]
        if not target_ids:
            return []
        results: List[Dict[str, Any]] = []
        for own in self.ownerships:
            if own["subject_id"] in target_ids:
                oid = own["owner_id"]
                owner_rec = self.persons.get(oid) if own["is_natural_person"] else self.entities.get(oid)
                if owner_rec:
                    results.append(
                        {
                            "owner_name": owner_rec["name"],
                            "is_natural_person": own["is_natural_person"],
                            "share_pct": own["share_pct"],
                            "birth_date": owner_rec.get("birth_date", ""),
                            "dataset": own["dataset"],
                        }
                    )
        return results

    def to_ftm_entities(self, entity_name: str) -> List[EntityProxy]:
        norm = (entity_name or "").strip().lower()
        target_ids = [sid for sid, e in self.entities.items() if (e.get("name") or "").strip().lower() == norm]
        if not target_ids:
            return []
        out: List[EntityProxy] = []
        for tid in target_ids:
            ent = self.entities[tid]
            eid = deterministic_entity_id(self.source_id, tid, prefix="bods")
            comp = ftm_model.make_entity("Company")
            comp.id = eid
            comp.add("name", ent["name"], quiet=True)
            comp.add("jurisdiction", ent.get("jurisdiction"), quiet=True)
            out.append(comp)
            for own in self.ownerships:
                if own["subject_id"] != tid:
                    continue
                oid = own["owner_id"]
                orec = self.persons.get(oid) if own["is_natural_person"] else self.entities.get(oid)
                if not orec:
                    continue
                ftm_oid = deterministic_entity_id(self.source_id, oid, prefix="bods")
                op = ftm_model.make_entity("Person" if own["is_natural_person"] else "Company")
                op.id = ftm_oid
                op.add("name", orec["name"], quiet=True)
                rel = ftm_model.make_entity("Ownership")
                rel.id = deterministic_entity_id(self.source_id, own["statement_id"], prefix="own")
                rel.add("owner", ftm_oid, quiet=True)
                rel.add("asset", eid, quiet=True)
                if own["share_pct"] is not None:
                    rel.add("percentage", str(own["share_pct"]), quiet=True)
                out.extend([op, rel])
        return out
