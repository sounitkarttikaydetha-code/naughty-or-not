"""Scheduled manual checks for non-automated sources (Part E)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import uuid

from modules.common.admin_auth import get_current_windows_user, is_current_user_admin
from modules.common.source_manager import get_sources_state_file, log_source_event

logger = logging.getLogger(__name__)

FREQUENCY_DAYS = {
    "daily": 1,
    "weekly": 7,
    "biweekly": 14,
    "monthly": 30,
    "quarterly": 90,
    "after each fatf plenary": 120,
}


def get_manual_checks_file() -> Path:
    return get_sources_state_file().parent / "manual_checks.json"


def load_manual_checks() -> List[Dict[str, Any]]:
    p = get_manual_checks_file()
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception as exc:
        logger.warning("Failed to load manual_checks.json: %s", exc)
        return []


def save_manual_checks(checks: List[Dict[str, Any]]) -> None:
    p = get_manual_checks_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(checks, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _freq_to_days(frequency: str, frequency_days: Optional[int] = None) -> int:
    if frequency_days is not None and int(frequency_days) > 0:
        return int(frequency_days)
    return FREQUENCY_DAYS.get(str(frequency or "").strip().lower(), 7)


def _same_user(a: str, b: str) -> bool:
    a_clean = str(a or "").strip().lower()
    b_clean = str(b or "").strip().lower()
    if not a_clean or not b_clean:
        return False
    return a_clean == b_clean or a_clean.split("\\")[-1] == b_clean.split("\\")[-1]


def assign_manual_check(
    source_id: str,
    assignee: str,
    frequency: str,
    what_to_check: str,
    actor: str = "",
    is_admin: Optional[bool] = None,
    frequency_days: Optional[int] = None,
    due_at: Optional[str] = None,
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Assign a scheduled manual check (administrators only)."""
    allowed = is_current_user_admin() if is_admin is None else bool(is_admin)
    resolved_actor = actor or get_current_windows_user()
    if not allowed:
        log_source_event(
            source_id,
            "ADMIN_DENIED",
            "",
            "",
            0,
            0,
            "",
            "",
            f"Non-admin {resolved_actor} attempted to assign manual check",
        )
        return False, "Administrator privileges required to assign manual checks.", None

    if not str(assignee or "").strip() or not str(what_to_check or "").strip():
        return False, "Assignee and check instructions are required.", None

    days = _freq_to_days(frequency, frequency_days)
    now = datetime.now(timezone.utc)
    next_due = due_at or (now + timedelta(days=days)).isoformat()
    chk = {
        "id": uuid.uuid4().hex[:10],
        "source_id": source_id,
        "assignee": assignee.strip(),
        "frequency": frequency.strip(),
        "frequency_days": days,
        "what_to_check": what_to_check.strip(),
        "assigned_by": resolved_actor,
        "assigned_at": now.isoformat(),
        "next_due_at": next_due,
        "last_checked_at": None,
        "last_outcome": None,
        "last_note": "",
        "update_alert_pending": False,
    }
    checks = load_manual_checks()
    checks.append(chk)
    save_manual_checks(checks)
    log_source_event(
        source_id,
        "MANUAL_CHECK_ASSIGNED",
        "",
        "",
        0,
        0,
        "",
        "",
        f"Assigned to {chk['assignee']} ({chk['frequency']}) by {resolved_actor}: {chk['what_to_check']}",
    )
    return True, f"Scheduled manual check assigned to {chk['assignee']}.", chk


def evaluate_manual_check_status(
    chk: Dict[str, Any], now: Optional[datetime] = None, max_age_days: int = 7
) -> Dict[str, Any]:
    """Return due/overdue/not_checked status for a scheduled manual check."""
    cur = now or datetime.now(timezone.utc)
    due_str = chk.get("next_due_at", "")
    is_due = False
    is_overdue = False
    is_not_checked = False
    overdue_days = 0.0
    if due_str:
        try:
            due_dt = datetime.fromisoformat(due_str.replace("Z", "+00:00"))
            if due_dt.tzinfo is None:
                due_dt = due_dt.replace(tzinfo=timezone.utc)
            delta_days = (cur - due_dt).total_seconds() / 86400.0
            if delta_days >= 0:
                is_due = True
                if delta_days > 0:
                    is_overdue = True
                    overdue_days = delta_days
                if delta_days > max_age_days:
                    is_not_checked = True
        except (ValueError, TypeError):
            pass
    return {
        "is_due": is_due,
        "is_overdue": is_overdue,
        "is_not_checked": is_not_checked,
        "overdue_days": round(overdue_days, 2),
    }


def get_due_checks_for_user(
    user: Optional[str] = None, now: Optional[datetime] = None
) -> List[Dict[str, Any]]:
    """Return all manual checks currently due for the named user."""
    cur_user = user or get_current_windows_user()
    out: List[Dict[str, Any]] = []
    for chk in load_manual_checks():
        if _same_user(chk.get("assignee", ""), cur_user):
            st = evaluate_manual_check_status(chk, now=now)
            if st["is_due"]:
                out.append({**chk, **st})
    return out


def complete_manual_check(
    check_id: str,
    outcome: str,
    note: str = "",
    actor: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Tuple[bool, str]:
    """
    Complete a scheduled manual check.
    outcome must be 'no_change' or 'update_found'.
    Only the assigned person may complete their check.
    """
    cur_user = actor or get_current_windows_user()
    cur_time = now or datetime.now(timezone.utc)
    if outcome not in ("no_change", "update_found"):
        return False, "Invalid outcome; expected 'no_change' or 'update_found'."

    checks = load_manual_checks()
    target = next((c for c in checks if c.get("id") == check_id), None)
    if not target:
        return False, f"Manual check '{check_id}' not found."

    if not _same_user(target.get("assignee", ""), cur_user):
        log_source_event(
            target["source_id"],
            "MANUAL_CHECK_UNAUTHORIZED",
            "",
            "",
            0,
            0,
            "",
            "",
            f"User {cur_user} attempted to complete check assigned to {target.get('assignee')}",
        )
        return False, f"Only {target.get('assignee')} can complete this check."

    days = int(target.get("frequency_days") or 7)
    target["last_checked_at"] = cur_time.isoformat()
    target["last_outcome"] = outcome
    target["last_note"] = str(note or "").strip()
    target["next_due_at"] = (cur_time + timedelta(days=days)).isoformat()

    if outcome == "no_change":
        target["update_alert_pending"] = False
        event_name = "MANUAL_CHECK_NO_CHANGE"
        msg = f"Checked by {cur_user}: no change. Next due {target['next_due_at'][:10]}."
    else:
        target["update_alert_pending"] = True
        event_name = "MANUAL_CHECK_UPDATE_FOUND"
        msg = f"Checked by {cur_user}: update found (administrators alerted to import update). Note: {target['last_note']}"

    save_manual_checks(checks)
    log_source_event(target["source_id"], event_name, "", "", 0, 0, "", "", msg)
    return True, msg
