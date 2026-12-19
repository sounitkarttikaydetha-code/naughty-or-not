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
