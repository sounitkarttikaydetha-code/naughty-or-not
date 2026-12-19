"""Real-life illustrative ownership structures for the Ownership Check tab.

Every structure is labelled:
"Illustrative structure from public information, <source>, <date>. Not a legal conclusion."

No sanctions status is asserted in the example data; every party is screened
through the live local engine when evaluated.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from modules.ownership.models import (
    ControlRelation,
    Counterparty,
    Holding,
    KeyPerson,
)

SHEREMETYEVO_SOURCE = "Interfax (21 Aug 2026) and Reuters (7 Aug 2026)"
SHEREMETYEVO_AS_OF = "21 Aug 2026"
SHEREMETYEVO_LABEL = (
    "Illustrative structure from public information, "
    "Interfax (21 Aug 2026) and Reuters (7 Aug 2026), 21 Aug 2026. "
    "Not a legal conclusion."
)

MAHAN_AIR_SOURCE = "US Treasury OFAC action (30 Jul 2026) and Treasury press release"
MAHAN_AIR_AS_OF = "30 Jul 2026"
MAHAN_AIR_LABEL = (
    "Illustrative structure from public information, "
    "US Treasury OFAC press release (30 Jul 2026), 30 Jul 2026. "
    "Not a legal conclusion."
)


EXAMPLE_STRUCTURES: Dict[str, Dict[str, str]] = {
    "sheremetyevo": {
        "key": "sheremetyevo",
        "title": "Sheremetyevo International Airport (Moscow)",
        "source": SHEREMETYEVO_SOURCE,
        "as_of": SHEREMETYEVO_AS_OF,
        "label": SHEREMETYEVO_LABEL,
    },
    "mahan_air": {
        "key": "mahan_air",
        "title": "Mahan Air network (OFAC 30 Jul 2026 action)",
        "source": MAHAN_AIR_SOURCE,
        "as_of": MAHAN_AIR_AS_OF,
        "label": MAHAN_AIR_LABEL,
    },
}


def build_sheremetyevo_example(include_domodedovo: bool = False) -> Dict[str, Any]:
    """Return Example A: Sheremetyevo International Airport JSC.

    No node carries a hardcoded sanctions flag; every party is screened live.
    The family trust is modelled with beneficiary split not disclosed so the
    UI can display the 0% to full-trust-share range and 'cannot be ruled out'
    assessment without changing any engine rules.
    """
    counterparty = Counterparty(
        name="Sheremetyevo International Airport JSC",
        jurisdiction="Russia",
        business_activity="Airport operator",
        entity_type="company",
    )

    holdings: List[Holding] = [
        Holding(
            shareholder_name="Sheremetyevo Holding LLC",
            entity_name="Sheremetyevo International Airport JSC",
            share_pct=66.06,
            holding_type="direct",
            source_document=SHEREMETYEVO_SOURCE,
            source_date=SHEREMETYEVO_AS_OF,
            verification_level="secondary_reporting",
            entity_type="company",
            country="Russia",
            notes="Direct majority shareholder.",
        ),
        Holding(
            shareholder_name="Russian Federal Agency for State Property Management",
            entity_name="Sheremetyevo International Airport JSC",
            share_pct=30.46,
            holding_type="direct",
            source_document=SHEREMETYEVO_SOURCE,
            source_date=SHEREMETYEVO_AS_OF,
            verification_level="secondary_reporting",
            entity_type="company",
            country="Russia",
            notes="Russian state holding (Rosimushchestvo). Reuters reported state cleared sale in Aug 2026.",
        ),
        Holding(
            shareholder_name="PJSC Aeroflot",
            entity_name="Sheremetyevo International Airport JSC",
            share_pct=2.43,
            holding_type="direct",
            source_document=SHEREMETYEVO_SOURCE,
            source_date=SHEREMETYEVO_AS_OF,
            verification_level="secondary_reporting",
            entity_type="company",
            country="Russia",
            notes="Direct minority airline shareholder.",
        ),
        Holding(
            shareholder_name="Airport Management",
            entity_name="Sheremetyevo International Airport JSC",
            share_pct=1.05,
            holding_type="direct",
            source_document=SHEREMETYEVO_SOURCE,
            source_date=SHEREMETYEVO_AS_OF,
            verification_level="secondary_reporting",
            entity_type="company",
            country="Russia",
            notes="Direct management shareholding.",
        ),
        Holding(
            shareholder_name="TPS Avia Holding Ltd ICLLC",
            entity_name="Sheremetyevo Holding LLC",
            share_pct=100.0,
            holding_type="direct",
            source_document=SHEREMETYEVO_SOURCE,
            source_date=SHEREMETYEVO_AS_OF,
            verification_level="secondary_reporting",
            entity_type="company",
            country="Russia",
            notes="Kaliningrad special administrative region; redomiciled from Cyprus at the end of 2022.",
        ),
        Holding(
            shareholder_name="Family Trust (Ponomarenko & Skorobogatko)",
            entity_name="TPS Avia Holding Ltd ICLLC",
            share_pct=65.22,
            holding_type="trust",
            source_document=SHEREMETYEVO_SOURCE,
            source_date=SHEREMETYEVO_AS_OF,
            verification_level="secondary_reporting",
            entity_type="trust",
            country="",
            notes="Beneficiary split not disclosed. Named families: Alexander Ponomarenko and Alexander Skorobogatko.",
        ),
        Holding(
            shareholder_name="Arkady Rotenberg",
            entity_name="TPS Avia Holding Ltd ICLLC",
            share_pct=34.78,
            holding_type="direct",
            source_document=SHEREMETYEVO_SOURCE,
            source_date=SHEREMETYEVO_AS_OF,
            verification_level="secondary_reporting",
            entity_type="person",
            country="Russia",
            notes="Reported direct stake in TPS Avia Holding Ltd ICLLC.",
        ),
    ]

    key_persons: List[KeyPerson] = [
        KeyPerson(
            name="Alexander Ponomarenko",
            role="beneficiary",
            entity_name="Family Trust (Ponomarenko & Skorobogatko)",
            target_name="Family Trust (Ponomarenko & Skorobogatko)",
            country="Russia",
        ),
        KeyPerson(
            name="Alexander Skorobogatko",
            role="beneficiary",
            entity_name="Family Trust (Ponomarenko & Skorobogatko)",
            target_name="Family Trust (Ponomarenko & Skorobogatko)",
            country="Russia",
        ),
    ]

    linked_edges: List[Dict[str, Any]] = []
    if include_domodedovo:
        linked_edges.append({
            "from": "Sheremetyevo International Airport JSC",
            "to": "Domodedovo Airport",
            "edge_type": "subsidiary",
            "label": "acquired 100% (Jan 2026, via Perspektiva)",
            "source_quality": "Secondary reporting (Reuters, 7 Aug 2026)",
            "entity_type": "company",
        })

    trust_disclosure = {
        "trust_name": "Family Trust (Ponomarenko & Skorobogatko)",
        "holding_in_parent_pct": 65.22,
        "parent_name": "TPS Avia Holding Ltd ICLLC",
        "parent_in_target_pct": 66.06,
        "effective_trust_pct": round(65.22 * 66.06 / 100.0, 2),
        "beneficiaries": [
            {"name": "Alexander Ponomarenko", "min_in_tps_pct": 0.0, "max_in_tps_pct": 65.22, "min_eff_pct": 0.0, "max_eff_pct": round(65.22 * 66.06 / 100.0, 2)},
            {"name": "Alexander Skorobogatko", "min_in_tps_pct": 0.0, "max_in_tps_pct": 65.22, "min_eff_pct": 0.0, "max_eff_pct": round(65.22 * 66.06 / 100.0, 2)},
        ],
        "split_status": "Beneficiary split not disclosed",
    }

    return {
        "key": "sheremetyevo",
        "title": "Sheremetyevo International Airport (Moscow)",
        "label": SHEREMETYEVO_LABEL,
        "source": SHEREMETYEVO_SOURCE,
        "as_of": SHEREMETYEVO_AS_OF,
        "counterparty": counterparty,
        "holdings": holdings,
        "control_relations": [],
        "key_persons": key_persons,
        "linked_edges": linked_edges,
        "trust_disclosure": trust_disclosure,
        "arithmetic_checks": {
            "rotenberg_effective_pct": round(34.78 * 66.06 / 100.0, 2),
            "trust_effective_pct": round(65.22 * 66.06 / 100.0, 2),
            "state_direct_pct": 30.46,
            "aeroflot_direct_pct": 2.43,
            "management_direct_pct": 1.05,
        },
        "secondary_reporting_nodes": [
            "Sheremetyevo Holding LLC",
            "TPS Avia Holding Ltd ICLLC",
            "Family Trust (Ponomarenko & Skorobogatko)",
            "Russian Federal Agency for State Property Management",
            "PJSC Aeroflot",
            "Airport Management",
            "Arkady Rotenberg",
        ],
        "supports_what_if": False,
    }


def build_mahan_air_example(tang_xin_pct: float = 50.0) -> Dict[str, Any]:
    """Return Example B: Mahan Air network.

    No node carries a hardcoded sanctions flag; every party is screened live.
    Association edges (general sales agents) are represented as 'linked' edges,
    NOT ownership. `tang_xin_pct` supports the 50% -> 49.9% what-if check for
    Shanghai Elite International Travel Co.
    """
    counterparty = Counterparty(
        name="Mahan Air",
        jurisdiction="Iran",
        business_activity="Airline",
        entity_type="company",
    )

    holdings: List[Holding] = [
        Holding(
            shareholder_name="Mol-Al-Movahedin Charity Institute",
            entity_name="Mahan Air",
            share_pct=100.0,
            holding_type="direct",
            source_document="Secondary reporting (described as IRGC-controlled)",
            source_date=MAHAN_AIR_AS_OF,
            verification_level="secondary_reporting",
            entity_type="company",
            country="Iran",
            notes="Secondary reporting only: reported as owner of Mahan Air and described as IRGC-controlled.",
        ),
        Holding(
            shareholder_name="Tang Xin",
            entity_name="Shanghai Elite International Travel Co",
            share_pct=float(tang_xin_pct),
            holding_type="direct",
            source_document=MAHAN_AIR_SOURCE,
            source_date=MAHAN_AIR_AS_OF,
            verification_level="official_registry",
            entity_type="person",
            country="China",
            dob="1969-12-16",
            id_number="110105196912164113",
            notes="OFAC record lists National ID 110105196912164113 (China) and a.k.a. TANG, Mike. Managing director of Shanghai Wings International Logistics Co.",
        ),
    ]

    control_relations: List[ControlRelation] = [
        ControlRelation(
            controller_name="Tang Xin",
            target_name="Shanghai Wings International Logistics Co",
            control_type="other",
            description="Managing director (OFAC 30 Jul 2026 release)",
            source_document=MAHAN_AIR_SOURCE,
        ),
    ]

    linked_edges: List[Dict[str, Any]] = [
        {
            "from": "Shanghai Elite International Travel Co",
            "to": "Mahan Air",
            "edge_type": "linked",
            "label": "linked to Mahan Air (China representative)",
            "source_quality": "Official source (OFAC 30 Jul 2026)",
            "entity_type": "company",
            "identifiers": "Tax ID 310104087826111 (China); Reg No 310104000567670; USCC 913101040878261110",
        },
        {
            "from": "Shanghai Wings International Logistics Co",
            "to": "Mahan Air",
            "edge_type": "linked",
            "label": "linked to Mahan Air (general sales agent)",
            "source_quality": "Official source (OFAC 30 Jul 2026)",
            "entity_type": "company",
            "identifiers": "Trade License 310142000159721 (China); USCC 91310000MA1H3GWY6C",
        },
        {
            "from": "Skiez Travels and Logistics Private Limited",
            "to": "Mahan Air",
            "edge_type": "linked",
            "label": "linked to Mahan Air (general sales agent, India)",
            "source_quality": "Official source (OFAC 30 Jul 2026)",
            "entity_type": "company",
            "identifiers": "CIN U60210JK2020PTC011906 (India); Tax ID (PAN) ABECS9772K (India)",
        },
        {
            "from": "Air Cargo Pro Limited",
            "to": "Mahan Air",
            "edge_type": "linked",
            "label": "linked to Mahan Air (general sales agent, Russia)",
            "source_quality": "Official source (OFAC 30 Jul 2026)",
            "entity_type": "company",
            "identifiers": "Tax ID 5047116112 (Russia)",
        },
    ]

    return {
        "key": "mahan_air",
        "title": "Mahan Air network (OFAC 30 Jul 2026 action)",
        "label": MAHAN_AIR_LABEL,
        "source": MAHAN_AIR_SOURCE,
        "as_of": MAHAN_AIR_AS_OF,
        "counterparty": counterparty,
        "holdings": holdings,
        "control_relations": control_relations,
        "key_persons": [],
        "linked_edges": linked_edges,
        "trust_disclosure": None,
        "secondary_reporting_nodes": [
            "Mol-Al-Movahedin Charity Institute",
        ],
        "supports_what_if": True,
        "what_if_target": "Shanghai Elite International Travel Co",
        "what_if_holder": "Tang Xin",
        "what_if_pct": float(tang_xin_pct),
    }


def extract_linked_parties_from_record(rec: Optional[Dict[str, Any]]) -> List[str]:
    """Parse 'Linked To: ...' references from a sanctions list record."""
    if not isinstance(rec, dict):
        return []
    rf = rec.get("raw_fields") or {}
    remarks = str(rf.get("remarks") or rec.get("remarks") or "")
    if not remarks:
        return []
    found: List[str] = []
    for m in re.finditer(r"Linked To:\s*([^.;\n]+)", remarks, flags=re.IGNORECASE):
        raw = m.group(1).strip().strip(".,; ")
        if raw and raw.lower() not in {x.lower() for x in found}:
            found.append(raw)
    return found


def build_prefill_from_hit(
    name: str,
    source_id: str = "",
    record_id: str = "",
    record: Optional[Dict[str, Any]] = None,
    country: str = "",
    registry_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Build session-state prefill data when clicking 'Run ownership check' on an organisation hit.

    Pulls offline links from:
      1. List record ('Linked To:' references)
      2. Offline local registry cache (GLEIF Golden Copy, BODS, MCA) if present
    """
    cp = Counterparty(
        name=(name or "").strip(),
        jurisdiction=(country or "").strip(),
        entity_type="company",
    )
    linked_parties = extract_linked_parties_from_record(record)
    linked_edges: List[Dict[str, Any]] = []
    seen = set()
    for lp in linked_parties:
        seen.add(lp.lower())
        linked_edges.append({
            "from": lp,
            "to": cp.name,
            "edge_type": "linked",
            "label": "linked (from list record, unverified)",
            "source_quality": f"From list record ({source_id} {record_id})".strip(),
            "entity_type": "company",
        })

    # Also pull offline GLEIF / BODS / MCA parents if local bulk files are loaded
    try:
        from modules.registries.local_cache import lookup_registry_relationships
        for reg in lookup_registry_relationships(cp.name, registry_dir=registry_dir):
            owner = str(reg.get("owner") or "").strip()
            if owner and owner.lower() not in seen:
                seen.add(owner.lower())
                linked_edges.append({
                    "from": owner,
                    "to": cp.name,
                    "edge_type": "linked",
                    "label": str(reg.get("relationship") or "linked (from local registry, unverified)"),
                    "source_quality": str(reg.get("source") or "Local registry cache"),
                    "entity_type": "company",
                })
    except Exception:
        pass

    label = (
        "Pre-filled from a screening hit and available offline records. Add verified shareholding percentages from official documents."
        if linked_edges
        else "Pre-filled from a screening hit. No linked parties or offline registry records (GLEIF/MCA/BODS) were found locally — load an example or upload a spreadsheet."
    )
    return {
        "key": "from_hit",
        "title": f"Pre-filled from hit: {cp.name}",
        "label": label,
        "counterparty": cp,
        "holdings": [],
        "control_relations": [],
        "key_persons": [],
        "linked_edges": linked_edges,
        "trust_disclosure": None,
        "secondary_reporting_nodes": [],
        "supports_what_if": False,
    }


def extract_ofac_identifiers(rec: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Extract CIN, Tax ID, USCC, Trade License, Registration, and National ID from OFAC remarks."""
    if not isinstance(rec, dict):
        return []
    rf = rec.get("raw_fields") or {}
    remarks = str(rf.get("remarks") or rec.get("remarks") or "")
    if not remarks:
        return []
    patterns = [
        ("CIN / Identification Number", r"Identification Number\s+([^;\n]+)"),
        ("Tax ID", r"Tax ID No\.\s+([^;\n]+)"),
        ("USCC", r"Unified Social Credit Code \(USCC\)\s+([^;\n]+)"),
        ("Trade License", r"Trade License No\.\s+([^;\n]+)"),
        ("Registration Number", r"Registration Number\s+([^;\n]+)"),
        ("National ID", r"National ID No\.\s+([^;\n]+)"),
    ]
    out: List[Dict[str, str]] = []
    for label, pat in patterns:
        for m in re.finditer(pat, remarks, flags=re.IGNORECASE):
            val = m.group(1).strip().strip(".,; ")
            if val:
                out.append({"label": label, "value": val})
    return out


def compute_trust_range_flags(trust_disclosure: Dict[str, Any], party_results: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Compute 'cannot be ruled out' range summary per named beneficiary and regime.

    Does NOT alter engine verdicts; strictly presents the undisclosed-split range
    (0% to full trust share) alongside the live screening results for each beneficiary.
    """
    rows: List[Dict[str, Any]] = []
    holding_in_parent = float(trust_disclosure.get("holding_in_parent_pct", 0.0))
    eff_trust = float(trust_disclosure.get("effective_trust_pct", 0.0))
    for ben in trust_disclosure.get("beneficiaries", []):
        bname = ben["name"]
        res = party_results.get(bname, {})
        regime_flags: Dict[str, str] = {}
        for reg_key, reg_label in (("us_ofac", "US"), ("eu_csl", "EU"), ("uk_csl", "UK")):
            hit = res.get(reg_key) or {}
            tier = hit.get("tier") or "NO_MATCH"
            if tier in ("POTENTIAL_MATCH", "POSSIBLE_MATCH_REVIEW"):
                if holding_in_parent >= 50.0:
                    regime_flags[reg_label] = (
                        f"Cannot be ruled out (could hold 0% to {holding_in_parent:.2f}% in holding; "
                        f"0% to {eff_trust:.2f}% effective)"
                    )
                else:
                    regime_flags[reg_label] = "Below 50% threshold even at full trust share"
            else:
                regime_flags[reg_label] = "No match found in this list"
        rows.append({
            "beneficiary": bname,
            "range_in_parent": f"0% to {holding_in_parent:.2f}%",
            "range_effective": f"0% to {eff_trust:.2f}%",
            "flags": regime_flags,
        })
    return rows
