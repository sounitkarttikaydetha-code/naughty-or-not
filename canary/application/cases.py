"""Application service for Light Case Handling (Part H)."""
import hashlib
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from canary.domain.models import Actor
from canary.domain.rules import READ_ROLES, SCREEN_ROLES, require_any_role

ALLOWED_CASE_TIERS = {
    "POTENTIAL_MATCH",
    "POSSIBLE_MATCH_REVIEW",
    "LIKELY",
    "POSSIBLE",
}

_DISPOSITION_MAP = {
    "confirmed match": "Confirmed match",
    "confirmed_match": "Confirmed match",
    "false positive": "False positive",
    "false_positive": "False positive",
    "escalated": "Escalated",
}


class CaseNotFoundError(Exception):
    """Raised when a requested case does not exist."""


class CaseValidationError(ValueError):
    """Raised when a case operation violates business rules."""


def _sanitize_filename(name: str) -> str:
    base = Path(name or "attachment.bin").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return (cleaned or "attachment.bin")[:120]


def normalize_disposition(value: str) -> str:
    key = (value or "").strip().lower()
    if key not in _DISPOSITION_MAP:
        raise CaseValidationError(
            "Invalid disposition. Must be one of: Confirmed match, False positive, Escalated."
        )
    return _DISPOSITION_MAP[key]


class CaseService:
    """Append-only light case workflow with no four-eyes approval chain."""

    def __init__(self, repo: Any, attachment_dir: Optional[Path] = None):
        self.repo = repo
        self.attachment_dir = Path(attachment_dir) if attachment_dir else None

    def open_case(
        self,
        actor: Actor,
        *,
        origin_type: str,
        alert_id: Optional[int] = None,
        screening_log_id: Optional[int] = None,
        subject_name: str = "",
        source_id: str = "",
        record_id: str = "",
        hit_tier: str = "",
        score: float = 0.0,
        notes: str = "",
        reason: str = "",
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, SCREEN_ROLES, "open_case")

        orig = (origin_type or "").strip().lower()
        if orig not in ("alert", "hit"):
            raise CaseValidationError("origin_type must be 'alert' or 'hit'.")

        resolved_subject = (subject_name or "").strip()
        resolved_source = (source_id or "").strip()
        resolved_record = (record_id or "").strip()
        resolved_tier = (hit_tier or "").strip().upper()
        resolved_score = float(score or 0.0)

        if orig == "alert":
            if alert_id is None:
                raise CaseValidationError("alert_id is required when origin_type is 'alert'.")
            alert = self.repo.get_alert(int(alert_id))
            if not alert:
                raise CaseNotFoundError(f"Alert {alert_id} not found.")
            resolved_subject = resolved_subject or str(alert.get("counterparty_name") or "").strip()
            resolved_source = resolved_source or str(alert.get("source_id") or "").strip()
            resolved_record = resolved_record or str(alert.get("record_id") or "").strip()
            resolved_tier = resolved_tier or str(alert.get("new_tier") or "").strip().upper()
            if not resolved_score:
                resolved_score = float(alert.get("score") or 0.0)
        else:
            if not resolved_subject:
                raise CaseValidationError("subject_name is required when opening a case from a hit.")
            if resolved_tier not in ALLOWED_CASE_TIERS:
                raise CaseValidationError(
                    "Only LIKELY (POTENTIAL_MATCH) or POSSIBLE (POSSIBLE_MATCH_REVIEW) hits can be opened as a case."
                )

        case_id = f"CASE-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}"
        entry = {
            "case_id": case_id,
            "opened_by": actor.user_id,
            "origin_type": orig,
            "alert_id": int(alert_id) if alert_id is not None else None,
            "screening_log_id": int(screening_log_id) if screening_log_id is not None else None,
            "subject_name": resolved_subject or "Unnamed Counterparty",
            "source_id": resolved_source,
            "record_id": resolved_record,
            "hit_tier": resolved_tier or "POTENTIAL_MATCH",
            "score": resolved_score,
            "notes": (notes or "").strip(),
            "reason": (reason or "").strip() or f"Case opened from {orig}",
        }
        return self.repo.create_case(entry)

    def get_case(self, actor: Actor, case_id: str) -> Dict[str, Any]:
        require_any_role(actor.roles, READ_ROLES, "get_case")
        case = self.repo.get_case(case_id)
        if not case:
            raise CaseNotFoundError(f"Case '{case_id}' not found.")
        return case

    def list_cases(self, actor: Actor, *, status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        require_any_role(actor.roles, READ_ROLES, "list_cases")
        return self.repo.list_cases(status=status, limit=limit)

    def apply_disposition(
        self,
        actor: Actor,
        *,
        case_id: str,
        disposition: str,
        reason: str,
        notes: str = "",
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, SCREEN_ROLES, "apply_disposition")
        existing = self.repo.get_case(case_id)
        if not existing:
            raise CaseNotFoundError(f"Case '{case_id}' not found.")

        canonical_disposition = normalize_disposition(disposition)
        clean_reason = (reason or "").strip()
        if not clean_reason:
            raise CaseValidationError("A non-empty reason is always required for a disposition.")

        self.repo.append_case_history(
            case_id=case_id,
            actor_id=actor.user_id,
            event_type="DISPOSITION",
            disposition=canonical_disposition,
            reason=clean_reason,
            details={"notes": (notes or "").strip()},
        )
        updated = self.repo.get_case(case_id)
        assert updated is not None
        return updated

    def add_attachment(
        self,
        actor: Actor,
        *,
        case_id: str,
        filename: str,
        raw_bytes: bytes,
        content_type: str = "application/octet-stream",
        note: str = "",
        max_bytes: int = 10 * 1024 * 1024,
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, SCREEN_ROLES, "add_case_attachment")
        existing = self.repo.get_case(case_id)
        if not existing:
            raise CaseNotFoundError(f"Case '{case_id}' not found.")
        if not raw_bytes:
            raise CaseValidationError("Attachment must not be empty.")
        if len(raw_bytes) > max_bytes:
            raise CaseValidationError(f"Attachment exceeds maximum size ({max_bytes} bytes).")

        safe_name = _sanitize_filename(filename)
        att_id = f"ATT-{uuid.uuid4().hex[:10].upper()}"
        digest = hashlib.sha256(raw_bytes).hexdigest()
        storage_rel = ""
        if self.attachment_dir is not None:
            target_dir = self.attachment_dir / case_id
            target_dir.mkdir(parents=True, exist_ok=True)
            target_path = target_dir / f"{att_id}_{safe_name}"
            target_path.write_bytes(raw_bytes)
            storage_rel = str(target_path)

        self.repo.add_case_attachment(
            case_id=case_id,
            attachment_id=att_id,
            uploaded_by=actor.user_id,
            filename=safe_name,
            content_type=(content_type or "application/octet-stream").strip()[:128],
            size_bytes=len(raw_bytes),
            sha256=digest,
            storage_path=storage_rel,
            note=(note or "").strip(),
        )
        updated = self.repo.get_case(case_id)
        assert updated is not None
        return updated

    def summarize_cases(self, actor: Actor, case_ids: Optional[List[str]] = None, limit: int = 50) -> List[Dict[str, Any]]:
        require_any_role(actor.roles, READ_ROLES, "summarize_cases")
        items: List[Dict[str, Any]] = []
        if case_ids:
            for cid in case_ids:
                c = self.repo.get_case(cid)
                if c:
                    items.append(c)
        else:
            items = self.repo.list_cases(limit=limit)

        summaries: List[Dict[str, Any]] = []
        for c in items:
            summaries.append(
                {
                    "case_id": c["case_id"],
                    "origin_type": c["origin_type"],
                    "subject_name": c["subject_name"],
                    "source_id": c.get("source_id") or "",
                    "record_id": c.get("record_id") or "",
                    "hit_tier": c.get("hit_tier") or "",
                    "status": c.get("status") or "OPEN",
                    "current_disposition": c.get("current_disposition") or "Pending",
                    "current_reason": c.get("current_reason") or "—",
                    "attachments_count": len(c.get("attachments") or []),
                    "history_count": len(c.get("history") or []),
                    "opened_by": c.get("opened_by") or "",
                    "last_actor": c.get("last_actor") or "",
                    "updated_at": str(c.get("updated_at") or ""),
                }
            )
        return summaries
