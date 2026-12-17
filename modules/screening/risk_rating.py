"""Rule-based Counterparty Risk Rating (Part D)."""
from __future__ import annotations

import getpass
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import yaml

from modules.common.paths import get_cache_dir

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RISK_SCORE_CONFIG_PATH = PROJECT_ROOT / "config" / "risk_score.yaml"
RISK_QUESTIONNAIRE_PATH = PROJECT_ROOT / "config" / "risk_questionnaire.yaml"
RISK_FORM_MAPPING_PATH = PROJECT_ROOT / "config" / "risk_form_mapping.yaml"

INDICATIVE_NOTICE = "Indicative risk rating for prioritising review; not a clearance."

_BAND_RANK = {"Low": 1, "Medium": 2, "High": 3, "Restricted": 4}


def load_risk_config(path: Optional[Path] = None) -> Dict[str, Any]:
    cfg_path = path or RISK_SCORE_CONFIG_PATH
    with open(cfg_path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_questionnaire_config(path: Optional[Path] = None) -> Dict[str, Any]:
    cfg_path = path or RISK_QUESTIONNAIRE_PATH
    with open(cfg_path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _get_risk_db(db_path: Optional[Path] = None) -> Path:
    return db_path or (get_cache_dir() / "risk_rating.db")


def _ensure_risk_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path))
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS rating_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            counterparty TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            overall_band TEXT NOT NULL,
            inherent_band TEXT NOT NULL,
            inherent_score INTEGER NOT NULL,
            findings_band TEXT NOT NULL,
            findings_score INTEGER NOT NULL,
            config_version TEXT NOT NULL,
            factors_json TEXT NOT NULL
        )
        """
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS risk_config_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            changed_at TEXT NOT NULL,
            changed_by TEXT NOT NULL,
            reason TEXT NOT NULL,
            old_value_json TEXT NOT NULL,
            new_value_json TEXT NOT NULL
        )
        """
    )
    con.commit()
    return con


def update_risk_config(
    updates: Dict[str, Any],
    user: Optional[str] = None,
    reason: str = "",
    path: Optional[Path] = None,
    audit_db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Update risk_score.yaml and log user, timestamp, old and new values."""
    cfg_path = path or RISK_SCORE_CONFIG_PATH
    old_cfg = load_risk_config(cfg_path)
    new_cfg = json.loads(json.dumps(old_cfg))
    for section, vals in updates.items():
        if isinstance(vals, dict) and isinstance(new_cfg.get(section), dict):
            new_cfg[section].update(vals)
        else:
            new_cfg[section] = vals

    with open(cfg_path, "w", encoding="utf-8") as fh:
        yaml.safe_dump(new_cfg, fh, sort_keys=False, allow_unicode=True)

    con = _ensure_risk_db(_get_risk_db(audit_db_path))
    try:
        con.execute(
            "INSERT INTO risk_config_audit (changed_at, changed_by, reason, old_value_json, new_value_json) VALUES (?, ?, ?, ?, ?)",
            (
                datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                user or getpass.getuser(),
                reason or "Config update",
                json.dumps(old_cfg, ensure_ascii=False),
                json.dumps(new_cfg, ensure_ascii=False),
            ),
        )
        con.commit()
    finally:
        con.close()
    return new_cfg


def get_risk_config_audit_log(audit_db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    p = _get_risk_db(audit_db_path)
    if not p.is_file():
        return []
    con = _ensure_risk_db(p)
    try:
        rows = con.execute(
            "SELECT changed_at, changed_by, reason, old_value_json, new_value_json FROM risk_config_audit ORDER BY id DESC"
        ).fetchall()
        return [
            {
                "changed_at": r[0],
                "changed_by": r[1],
                "reason": r[2],
                "old_value": json.loads(r[3]),
                "new_value": json.loads(r[4]),
            }
            for r in rows
        ]
    finally:
        con.close()


def score_to_band(score: int, cfg: Optional[Dict[str, Any]] = None) -> str:
    cfg = cfg or load_risk_config()
    bands = cfg.get("bands") or {}
    low_max = int((bands.get("Low") or {}).get("max", 20))
    med_max = int((bands.get("Medium") or {}).get("max", 50))
    if score <= low_max:
        return "Low"
    if score <= med_max:
        return "Medium"
    return "High"


def get_screening_policy_for_band(band: str, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Return review/rescreening/screening policy. Never reduces lists or thresholds below default."""
    cfg = cfg or load_risk_config()
    pol = dict((cfg.get("policy") or {}).get(band) or (cfg.get("policy") or {}).get("Low") or {})
    pol["reduces_default_lists"] = False
    pol["reduces_default_thresholds"] = False
    return pol


def _default_country_exposure_classifier(country: str, cfg: Dict[str, Any]) -> Dict[str, bool]:
    c_low = (country or "").strip().lower()
    comp_list = [x.lower() for x in (cfg.get("comprehensive_sanctions_jurisdictions") or [])]
    if any(x in c_low for x in comp_list):
        return {"comprehensive": True, "fatf_black": False, "fatf_grey": False, "eu_high_risk": False}
    try:
        from modules.screening.country import CountryEngine
        ce = CountryEngine()
        res = ce.screen_country(country)
        fatf = str(res.get("fatf_status") or "").upper()
        regimes = [str(r).upper() for r in (res.get("regimes") or [])]
        return {
            "comprehensive": any("COMPREHENSIVE" in r for r in regimes),
            "fatf_black": "HIGH_RISK" in fatf or "CALL_FOR_ACTION" in fatf,
            "fatf_grey": "INCREASED_MONITORING" in fatf,
            "eu_high_risk": bool(res.get("eu_high_risk")),
        }
    except Exception:
        return {"comprehensive": False, "fatf_black": False, "fatf_grey": False, "eu_high_risk": False}


def compute_counterparty_risk_rating(
    counterparty_name: str,
    screening_findings: Optional[Dict[str, Any]] = None,
    ownership_findings: Optional[Dict[str, Any]] = None,
    inherent_inputs: Optional[Dict[str, Any]] = None,
    country_classifier: Optional[Callable[[str, Dict[str, Any]], Dict[str, bool]]] = None,
    cfg: Optional[Dict[str, Any]] = None,
    history_db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Compute rule-based two-layer counterparty risk rating (D1-D5)."""
    cfg = cfg or load_risk_config()
    sf = screening_findings or {}
    of = ownership_findings or {}
    inh = inherent_inputs or {}
    f_pts = cfg.get("findings_factors") or {}
    i_pts = cfg.get("inherent_factors") or {}
    classifier = country_classifier or _default_country_exposure_classifier

    factors: List[Dict[str, Any]] = []
    overrides: List[str] = []

    def add_factor(layer: str, key: str, pts: int, detail: str = "") -> None:
        if pts > 0:
            factors.append({"layer": layer, "factor": key, "points": int(pts), "detail": detail})

    # --- Layer 1: Findings risk ---
    if sf.get("unresolved_likely_hit"):
        add_factor("Findings", "unresolved_likely_hit", int(f_pts.get("unresolved_likely_hit", 40)))
    elif sf.get("unresolved_possible_hit"):
        add_factor("Findings", "unresolved_possible_hit", int(f_pts.get("unresolved_possible_hit", 20)))

    if of.get("listed_owner_below_threshold"):
        add_factor("Findings", "listed_owner_below_threshold", int(f_pts.get("listed_owner_below_threshold", 25)))
    if float(of.get("undisclosed_ownership_pct") or 0) > 0:
        add_factor("Findings", "undisclosed_ownership_gt_zero", int(f_pts.get("undisclosed_ownership_gt_zero", 15)))
    if of.get("kyc_incomplete_20pct_holder"):
        add_factor("Findings", "kyc_incomplete_20pct_holder", int(f_pts.get("kyc_incomplete_20pct_holder", 10)))
    if sf.get("aircraft_bis_list"):
        add_factor("Findings", "aircraft_bis_list", int(f_pts.get("aircraft_bis_list", 30)))
    if sf.get("airline_eu_safety_ban"):
        add_factor("Findings", "airline_eu_safety_ban", int(f_pts.get("airline_eu_safety_ban", 15)))
    if sf.get("faa_category_2_state"):
        add_factor("Findings", "faa_category_2_state", int(f_pts.get("faa_category_2_state", 5)))
    if int(of.get("ownership_layers") or 0) > 3:
        add_factor("Findings", "ownership_layers_gt_3", int(f_pts.get("ownership_layers_gt_3", 10)))
    if of.get("nominee_or_trust_holdings"):
        add_factor("Findings", "nominee_or_trust_holdings", int(f_pts.get("nominee_or_trust_holdings", 10)))
    if of.get("ownership_change_12m"):
        add_factor("Findings", "ownership_change_12m", int(f_pts.get("ownership_change_12m", 5)))
    if of.get("self_declared_ownership_only"):
        add_factor("Findings", "self_declared_ownership_only", int(f_pts.get("self_declared_ownership_only", 5)))
    if of.get("missing_dob_or_id_key_persons") or sf.get("missing_dob_or_id_key_persons"):
        add_factor("Findings", "missing_dob_or_id_key_persons", int(f_pts.get("missing_dob_or_id_key_persons", 5)))

    # --- Layer 2: Inherent risk ---
    countries: Sequence[str] = inh.get("exposure_countries") or []
    if isinstance(countries, str):
        countries = [c.strip() for c in countries.split(",") if c.strip()]
    for c in countries:
        cl = classifier(c, cfg)
        if cl.get("comprehensive"):
            add_factor("Inherent", "comprehensive_sanctions_country", int(i_pts.get("comprehensive_sanctions_country", 40)), c)
        if cl.get("fatf_black"):
            add_factor("Inherent", "fatf_black_list", int(i_pts.get("fatf_black_list", 30)), c)
        if cl.get("fatf_grey"):
            add_factor("Inherent", "fatf_grey_list", int(i_pts.get("fatf_grey_list", 15)), c)
        if cl.get("eu_high_risk"):
            add_factor("Inherent", "eu_high_risk_third_country", int(i_pts.get("eu_high_risk_third_country", 10)), c)

    sector_low = str(inh.get("sector") or "").strip().lower()
    if sector_low in [s.lower() for s in (cfg.get("high_risk_sectors") or [])]:
        add_factor("Inherent", "high_risk_sector", int(i_pts.get("high_risk_sector", 5)), inh.get("sector", ""))

    pay_low = str(inh.get("payment_route") or "").strip().lower()
    if inh.get("third_party_or_cross_border_payment") or ("third-party" in pay_low) or ("cross-border" in pay_low):
        add_factor("Inherent", "third_party_or_cross_border_payment", int(i_pts.get("third_party_or_cross_border_payment", 10)))

    # Overrides to Restricted
    if sf.get("confirmed_match"):
        overrides.append("Confirmed sanctions match")
    if of.get("ownership_threshold_met"):
        overrides.append("OFAC/EU/UK ownership threshold met")
    inc_country = str(inh.get("incorporation_country") or "").strip()
    if inc_country and classifier(inc_country, cfg).get("comprehensive"):
        overrides.append(f"Incorporated in comprehensively sanctioned jurisdiction ({inc_country})")

    inherent_score = sum(f["points"] for f in factors if f["layer"] == "Inherent")
    findings_score = sum(f["points"] for f in factors if f["layer"] == "Findings")
    total_score = inherent_score + findings_score
    inherent_band = score_to_band(inherent_score, cfg)
    findings_band = score_to_band(findings_score, cfg)

    if overrides:
        overall_band = "Restricted"
    else:
        overall_band = inherent_band if _BAND_RANK[inherent_band] >= _BAND_RANK[findings_band] else findings_band

    policy = get_screening_policy_for_band(overall_band, cfg)

    # Append-only rating history & change alert
    con = _ensure_risk_db(_get_risk_db(history_db_path))
    previous_band = None
    band_changed = False
    try:
        prev = con.execute(
            "SELECT overall_band FROM rating_history WHERE counterparty=? ORDER BY id DESC LIMIT 1",
            (counterparty_name,),
        ).fetchone()
        if prev:
            previous_band = prev[0]
            band_changed = previous_band != overall_band
        con.execute(
            """
            INSERT INTO rating_history
            (counterparty, recorded_at, overall_band, inherent_band, inherent_score, findings_band, findings_score, config_version, factors_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                counterparty_name,
                datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                overall_band,
                inherent_band,
                inherent_score,
                findings_band,
                findings_score,
                str(cfg.get("version", "1.0")),
                json.dumps(factors, ensure_ascii=False),
            ),
        )
        con.commit()
    finally:
        con.close()

    return {
        "counterparty": counterparty_name,
        "overall_band": overall_band,
        "inherent_band": inherent_band,
        "inherent_score": inherent_score,
        "findings_band": findings_band,
        "findings_score": findings_score,
        "total_score": total_score,
        "factors": factors,
        "overrides": overrides,
        "policy": policy,
        "config_version": str(cfg.get("version", "1.0")),
        "notice": INDICATIVE_NOTICE,
        "previous_band": previous_band,
        "band_changed": band_changed,
    }
