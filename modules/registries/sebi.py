"""SEBI debarred entities and enforcement orders Indian watchlist layer."""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any, Dict, List, Optional

from followthemoney import model as ftm_model
from followthemoney.proxy import EntityProxy
from rapidfuzz import fuzz

from modules.ftm.store import deterministic_entity_id


def _norm_id(val: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (val or "").upper())


class SEBIClient:
    """SEBI debarred/enforcement orders screening client (INFO/POSSIBLE unless exact identifier match)."""

    source_id = "in_sebi_debarred"
    source_url = "https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=2&ssid=9&smid=0"

    def __init__(self):
        self.entities: List[Dict[str, Any]] = []

    def load_records(self, records: List[Dict[str, Any]]) -> int:
        count = 0
        for r in records:
            name = str(r.get("name") or r.get("entity_name") or "").strip()
            if not name:
                continue
            self.entities.append(
                {
                    "id": str(r.get("id") or r.get("order_no") or f"SEBI-{count+1}"),
                    "name": name,
                    "pan": _norm_id(str(r.get("pan") or "")),
                    "cin": _norm_id(str(r.get("cin") or "")),
                    "order_date": str(r.get("order_date") or ""),
                    "order_no": str(r.get("order_no") or ""),
                    "debarment_period": str(r.get("debarment_period") or r.get("status") or "Debarred"),
                }
            )
            count += 1
        return count

    def load_csv_text(self, text: str) -> int:
        rows = [dict(r) for r in csv.DictReader(io.StringIO(text))]
        return self.load_records(rows)

    def screen(self, query: str, *, identifiers: Optional[List[str]] = None) -> Dict[str, Any]:
        """Screen name/ID against SEBI debarred list; capped at POSSIBLE unless exact entity + ID match."""
        q = (query or "").strip()
        if not q:
            return {"tier": "NO_MATCH", "source": self.source_id, "hits": []}

        norm_q_ids = {_norm_id(x) for x in (identifiers or []) if _norm_id(x)}
        hits: List[Dict[str, Any]] = []
        for ent in self.entities:
            sim = fuzz.token_set_ratio(q.lower(), ent["name"].lower()) / 100.0
            ent_ids = {x for x in (ent.get("pan"), ent.get("cin")) if x}
            id_exact = bool(norm_q_ids and (norm_q_ids & ent_ids))
            exact_name = q.lower() == ent["name"].lower()

            if id_exact and sim >= 0.70:
                tier = "POTENTIAL_MATCH"
                reason = "sebi_exact_entity_and_identifier"
            elif exact_name or sim >= 0.80:
                tier = "POSSIBLE_MATCH_REVIEW"
                reason = "sebi_name_match_requires_verification"
            elif sim >= 0.65:
                tier = "BELOW_THRESHOLD"
                reason = "sebi_partial_name_info"
            else:
                continue

            hits.append(
                {
                    "id": ent["id"],
                    "name": ent["name"],
                    "tier": tier,
                    "score": round(sim, 4),
                    "reason": reason,
                    "pan": ent["pan"],
                    "cin": ent["cin"],
                    "order_no": ent["order_no"],
                    "order_date": ent["order_date"],
                    "debarment_period": ent["debarment_period"],
                }
            )

        hits.sort(key=lambda h: (h["tier"] == "POTENTIAL_MATCH", h["tier"] == "POSSIBLE_MATCH_REVIEW", h["score"]), reverse=True)
        top_tier = hits[0]["tier"] if hits else "NO_MATCH"
        return {"tier": top_tier, "source": self.source_id, "hits": hits}

    def to_ftm_entities(self) -> List[EntityProxy]:
        out: List[EntityProxy] = []
        for ent in self.entities:
            eid = deterministic_entity_id(self.source_id, ent["id"], prefix="sebi")
            le = ftm_model.make_entity("LegalEntity")
            le.id = eid
            le.add("name", ent["name"], quiet=True)
            le.add("topics", "debarment", quiet=True)
            sanc = ftm_model.make_entity("Sanction")
            sanc.id = deterministic_entity_id(self.source_id, f"{ent['id']}:order", prefix="sn")
            sanc.add("entity", eid, quiet=True)
            sanc.add("authority", "SEBI (India)", quiet=True)
            sanc.add("program", ent["debarment_period"], quiet=True)
            sanc.add("listingDate", ent["order_date"], quiet=True)
            sanc.add("recordId", ent["order_no"] or ent["id"], quiet=True)
            out.extend([le, sanc])
        return out
