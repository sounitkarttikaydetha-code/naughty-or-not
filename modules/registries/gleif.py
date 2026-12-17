"""GLEIF Level 1 and Level 2 (Golden Copy, CC0) bulk offline registry loader."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from followthemoney import model as ftm_model
from followthemoney.proxy import EntityProxy

from modules.ftm.store import deterministic_entity_id

GLEIF_DISCLAIMER = "accounting parent (GLEIF), not ownership percentage or UBO"


class GLEIFRegistry:
    """Offline GLEIF Level 1 (entity) and Level 2 (direct/ultimate accounting parents, exceptions)."""

    source_id = "gleif_golden_copy"
    licence = "CC0 1.0 Universal"

    def __init__(self):
        self.l1_by_lei: Dict[str, Dict[str, Any]] = {}
        self.l1_by_name: Dict[str, str] = {}
        self.l2_by_child: Dict[str, Dict[str, Any]] = {}
        self.exceptions_by_child: Dict[str, List[Dict[str, str]]] = {}

    def load_l1_json(self, payload: Any) -> int:
        records = payload if isinstance(payload, list) else payload.get("data", [])
        count = 0
        for item in records:
            lei = str(item.get("lei") or item.get("LEI") or item.get("id") or "").strip().upper()
            attrs = item.get("attributes") or item
            ent = attrs.get("entity") or attrs
            legal_name = (
                (ent.get("legalName") or {}).get("name")
                if isinstance(ent.get("legalName"), dict)
                else ent.get("legalName")
            ) or ent.get("legal_name") or item.get("name") or ""
            if not lei or not legal_name:
                continue
            jur = ent.get("jurisdiction") or ent.get("Entity.LegalJurisdiction") or ""
            status = ent.get("status") or ent.get("Entity.EntityStatus") or ""
            self.l1_by_lei[lei] = {"lei": lei, "legal_name": str(legal_name), "jurisdiction": str(jur), "status": str(status)}
            self.l1_by_name[str(legal_name).strip().lower()] = lei
            count += 1
        return count

    def load_l2_json(self, payload: Any) -> int:
        records = payload if isinstance(payload, list) else payload.get("relationships", payload.get("data", []))
        count = 0
        for item in records:
            child = str(item.get("child_lei") or item.get("StartNode.NodeID") or "").strip().upper()
            parent = str(item.get("parent_lei") or item.get("EndNode.NodeID") or "").strip().upper()
            rel_type = str(item.get("relationship_type") or item.get("Relationship.RelationshipType") or "").strip().upper()
            exception_reason = str(item.get("exception_reason") or item.get("Exception.Reason") or "").strip()
            if not child:
                continue
            if exception_reason:
                self.exceptions_by_child.setdefault(child, []).append(
                    {"relationship_type": rel_type or "ACCOUNTING_CONSOLIDATION", "reason": exception_reason}
                )
                count += 1
                continue
            entry = self.l2_by_child.setdefault(child, {})
            if "ULTIMATE" in rel_type:
                entry["ultimate_parent_lei"] = parent
            else:
                entry["direct_parent_lei"] = parent
            count += 1
        return count

    def load_l1_csv_text(self, text: str) -> int:
        count = 0
        for row in csv.DictReader(io.StringIO(text)):
            lei = (row.get("LEI") or row.get("lei") or "").strip().upper()
            name = (row.get("Entity.LegalName") or row.get("legal_name") or "").strip()
            if not lei or not name:
                continue
            self.l1_by_lei[lei] = {
                "lei": lei,
                "legal_name": name,
                "jurisdiction": (row.get("Entity.LegalJurisdiction") or row.get("jurisdiction") or "").strip(),
                "status": (row.get("Entity.EntityStatus") or row.get("status") or "").strip(),
            }
            self.l1_by_name[name.lower()] = lei
            count += 1
        return count

    def lookup(self, lei_or_name: str) -> Dict[str, Any]:
        q = (lei_or_name or "").strip()
        lei = q.upper() if q.upper() in self.l1_by_lei else self.l1_by_name.get(q.lower(), "")
        if not lei or lei not in self.l1_by_lei:
            return {"found": False, "label": GLEIF_DISCLAIMER, "reporting_exceptions": []}
        ent = self.l1_by_lei[lei]
        rel = self.l2_by_child.get(lei, {})
        dir_lei = rel.get("direct_parent_lei", "")
        ult_lei = rel.get("ultimate_parent_lei", "")
        return {
            "found": True,
            "lei": lei,
            "legal_name": ent["legal_name"],
            "jurisdiction": ent["jurisdiction"],
            "status": ent["status"],
            "label": GLEIF_DISCLAIMER,
            "direct_parent": self.l1_by_lei.get(dir_lei, {"lei": dir_lei, "legal_name": dir_lei}) if dir_lei else None,
            "ultimate_parent": self.l1_by_lei.get(ult_lei, {"lei": ult_lei, "legal_name": ult_lei}) if ult_lei else None,
            "reporting_exceptions": list(self.exceptions_by_child.get(lei, [])),
        }

    def to_ftm_entities(self, lei_or_name: str) -> List[EntityProxy]:
        info = self.lookup(lei_or_name)
        if not info["found"]:
            return []
        eid = deterministic_entity_id(self.source_id, info["lei"], prefix="lei")
        comp = ftm_model.make_entity("Company")
        comp.id = eid
        comp.add("name", info["legal_name"], quiet=True)
        comp.add("leiCode", info["lei"], quiet=True)
        comp.add("jurisdiction", info["jurisdiction"], quiet=True)
        out: List[EntityProxy] = [comp]

        for role_key in ("direct_parent", "ultimate_parent"):
            par = info.get(role_key)
            if not par or not par.get("lei"):
                continue
            pid = deterministic_entity_id(self.source_id, par["lei"], prefix="lei")
            p_ent = ftm_model.make_entity("Company")
            p_ent.id = pid
            p_ent.add("name", par.get("legal_name") or par["lei"], quiet=True)
            p_ent.add("leiCode", par["lei"], quiet=True)
            rel = ftm_model.make_entity("Ownership")
            rel.id = deterministic_entity_id(self.source_id, f"{par['lei']}->{info['lei']}:{role_key}", prefix="own")
            rel.add("owner", pid, quiet=True)
            rel.add("asset", eid, quiet=True)
            rel.add("role", f"{role_key} ({GLEIF_DISCLAIMER})", quiet=True)
            out.extend([p_ent, rel])
        return out
