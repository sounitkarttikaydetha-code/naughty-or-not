"""Application service for SAP & Ariba Integration via Group Middleware (Part I)."""
import hashlib
import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Protocol

from canary.domain.models import Actor
from canary.domain.rules import READ_ROLES, SCREEN_ROLES, require_any_role

ALLOWED_SOURCE_SYSTEMS = {"SAP_S4HANA", "SAP_ARIBA", "GROUP_MIDDLEWARE"}
_EVENT_TYPE_ALIASES = {
    "create": "vendor.created",
    "created": "vendor.created",
    "vendor.created": "vendor.created",
    "name_change": "vendor.name_changed",
    "name_changed": "vendor.name_changed",
    "vendor.name_changed": "vendor.name_changed",
    "address_change": "vendor.address_changed",
    "address_changed": "vendor.address_changed",
    "vendor.address_changed": "vendor.address_changed",
    "bank_change": "vendor.bank_changed",
    "bank_changed": "vendor.bank_changed",
    "vendor.bank_changed": "vendor.bank_changed",
    "ownership_change": "vendor.ownership_changed",
    "ownership_changed": "vendor.ownership_changed",
    "vendor.ownership_changed": "vendor.ownership_changed",
}


class IntegrationValidationError(ValueError):
    """Raised when an integration payload violates contract rules."""


class IntegrationNotFoundError(KeyError):
    """Raised when a vendor or DLQ record does not exist."""


class MiddlewareOutboundPort(Protocol):
    """Port implemented by adapters sending outbound vendor status to Group middleware."""

    def push_vendor_status(self, payload: Dict[str, Any]) -> Dict[str, Any]: ...


class _NoOpOutboundAdapter:
    def push_vendor_status(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return {"accepted": True, "mode": "local_noop", "vendor_id": payload.get("vendor_id")}


def normalize_event_type(event_type: str) -> str:
    key = (event_type or "").strip().lower()
    if key not in _EVENT_TYPE_ALIASES:
        raise IntegrationValidationError(
            f"Unsupported integration event_type '{event_type}'."
        )
    return _EVENT_TYPE_ALIASES[key]


class IntegrationMiddlewareService:
    """
    Contract-first integration orchestrator.
    Communicates exclusively with Group integration middleware adapters (no point-to-point ERP links).
    """

    def __init__(
        self,
        repo: Any,
        screening_port: Any,
        case_service: Any,
        outbound_adapter: Optional[MiddlewareOutboundPort] = None,
        max_retries: int = 3,
        retry_backoff_seconds: float = 0.05,
    ):
        self.repo = repo
        self.screening_port = screening_port
        self.case_service = case_service
        self.outbound = outbound_adapter or _NoOpOutboundAdapter()
        self.max_retries = max(1, int(max_retries))
        self.retry_backoff_seconds = max(0.0, float(retry_backoff_seconds))

    def process_inbound_event(
        self,
        actor: Actor,
        event: Dict[str, Any],
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, SCREEN_ROLES, "integration_inbound_event")

        key = (idempotency_key or event.get("idempotency_key") or "").strip()
        if not key:
            raise IntegrationValidationError("idempotency_key is required for inbound integration events.")

        source_system = (event.get("source_system") or "").strip().upper()
        if source_system not in ALLOWED_SOURCE_SYSTEMS:
            raise IntegrationValidationError(
                f"source_system must be one of {sorted(ALLOWED_SOURCE_SYSTEMS)}"
            )

        event_type = normalize_event_type(event.get("event_type", ""))
        vendor_id = (event.get("vendor_id") or "").strip()
        vendor_name = (event.get("vendor_name") or "").strip()
        event_id = (event.get("event_id") or f"EVT-{uuid.uuid4().hex[:10].upper()}").strip()
        if not vendor_id or not vendor_name:
            raise IntegrationValidationError("vendor_id and vendor_name are required.")

        canonical_payload = json.dumps(
            {
                "source_system": source_system,
                "event_type": event_type,
                "vendor_id": vendor_id,
                "vendor_name": vendor_name,
                "country": event.get("country") or "",
                "address": event.get("address") or "",
                "bank_account_iban": event.get("bank_account_iban") or "",
                "identifiers": event.get("identifiers") or [],
                "ownership_holdings": event.get("ownership_holdings") or [],
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        payload_hash = hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()

        # 1. Idempotency check
        existing_idem = self.repo.get_integration_idempotency(key)
        if existing_idem:
            if existing_idem["payload_sha256"] != payload_hash:
                raise IntegrationValidationError(
                    f"Idempotency key '{key}' already used with different payload."
                )
            cached = json.loads(existing_idem["response_json"])
            cached["idempotent_replay"] = True
            return cached

        # 2. Screen vendor via core engine
        identifiers = [str(x).strip() for x in (event.get("identifiers") or []) if str(x).strip()]
        screen_res = self.screening_port.screen_entity(
            vendor_name,
            query_type="organisation",
            identifiers=identifiers or None,
        )
        tier = str(screen_res.get("overall_tier") or "NO_MATCH")
        top_src = str(screen_res.get("top_source_id") or "")
        max_score = float(screen_res.get("max_score") or 0.0)

        # Optional ownership check on ownership change events
        ownership_eval: Optional[Dict[str, Any]] = None
        holdings = event.get("ownership_holdings") or []
        if event_type == "vendor.ownership_changed" and holdings:
            ownership_eval = self.screening_port.evaluate_ownership(
                vendor_name,
                holdings,
                auto_screen=True,
            )
            if str(ownership_eval.get("status", "")).upper() in ("OFAC_50_MATCH", "CONTROL_RISK"):
                tier = "POTENTIAL_MATCH"

        # Determine release status and auto-open case on LIKELY / POSSIBLE hits
        case_reference: Optional[str] = None
        if tier in ("POTENTIAL_MATCH", "LIKELY"):
            screening_status = "blocked"
            reason = f"High-confidence sanctions hit ({tier}) on {event_type}"
            opened = self.case_service.open_case(
                actor,
                origin_type="hit",
                subject_name=vendor_name,
                source_id=source_system.lower(),
                record_id=top_src,
                hit_tier=tier,
                score=max_score * 100.0 if max_score <= 1.0 else max_score,
                notes=f"Auto-opened via {source_system} {event_type} ({vendor_id})",
                reason=reason,
            )
            case_reference = opened["case_id"]
        elif tier in ("POSSIBLE_MATCH_REVIEW", "POSSIBLE"):
            screening_status = "pending"
            reason = f"Possible sanctions match ({tier}) requires compliance review"
            opened = self.case_service.open_case(
                actor,
                origin_type="hit",
                subject_name=vendor_name,
                source_id=source_system.lower(),
                record_id=top_src,
                hit_tier=tier,
                score=max_score * 100.0 if max_score <= 1.0 else max_score,
                notes=f"Auto-opened via {source_system} {event_type} ({vendor_id})",
                reason=reason,
            )
            case_reference = opened["case_id"]
        else:
            screening_status = "cleared"
            reason = f"Screened via {event_type}: {tier}"

        now_iso = datetime.now(timezone.utc).isoformat()
        outbound_payload = {
            "vendor_id": vendor_id,
            "vendor_name": vendor_name,
            "source_system": source_system,
            "last_event_id": event_id,
            "last_event_type": event_type,
            "screening_status": screening_status,
            "hit_tier": tier,
            "case_reference": case_reference,
            "reason": reason,
            "updated_at": now_iso,
        }

        self.repo.upsert_vendor_status(outbound_payload)

        # 3. Dispatch outbound status via Group middleware with retries & DLQ
        delivery_status, attempts, dlq_id, last_err = self._deliver_with_retry_or_dlq(
            source_system=source_system,
            event_id=event_id,
            idempotency_key=key,
            vendor_id=vendor_id,
            event_type=event_type,
            outbound_payload=outbound_payload,
        )

        self.repo.append_integration_event_log(
            {
                "source_system": source_system,
                "event_id": event_id,
                "idempotency_key": key,
                "vendor_id": vendor_id,
                "event_type": event_type,
                "delivery_status": delivery_status,
                "attempts": attempts,
                "case_reference": case_reference,
                "details": {
                    "screening_status": screening_status,
                    "hit_tier": tier,
                    "dlq_id": dlq_id,
                    "last_error": last_err,
                    "ownership_evaluated": ownership_eval is not None,
                },
            }
        )

        result = {
            "event_id": event_id,
            "idempotency_key": key,
            "source_system": source_system,
            "event_type": event_type,
            "vendor_id": vendor_id,
            "vendor_name": vendor_name,
            "screening_status": screening_status,
            "hit_tier": tier,
            "case_reference": case_reference,
            "delivery_status": delivery_status,
            "attempts": attempts,
            "dlq_id": dlq_id,
            "idempotent_replay": False,
        }
        self.repo.save_integration_idempotency(
            idempotency_key=key,
            source_system=source_system,
            event_type=event_type,
            vendor_id=vendor_id,
            payload_sha256=payload_hash,
            response=result,
        )
        return result

    def _deliver_with_retry_or_dlq(
        self,
        *,
        source_system: str,
        event_id: str,
        idempotency_key: str,
        vendor_id: str,
        event_type: str,
        outbound_payload: Dict[str, Any],
    ):
        last_err = ""
        for attempt in range(1, self.max_retries + 1):
            try:
                self.outbound.push_vendor_status(outbound_payload)
                status = "DELIVERED" if attempt == 1 else "DELIVERED_AFTER_RETRY"
                return status, attempt, None, ""
            except Exception as exc:
                last_err = str(exc)
                if attempt < self.max_retries and self.retry_backoff_seconds > 0:
                    time.sleep(self.retry_backoff_seconds * attempt)

        dlq_id = f"DLQ-{uuid.uuid4().hex[:10].upper()}"
        self.repo.create_dlq_entry(
            {
                "dlq_id": dlq_id,
                "source_system": source_system,
                "event_id": event_id,
                "idempotency_key": idempotency_key,
                "vendor_id": vendor_id,
                "event_type": event_type,
                "payload": outbound_payload,
                "attempts": self.max_retries,
                "last_error": last_err,
            }
        )
        return "DEAD_LETTERED", self.max_retries, dlq_id, last_err

    def _sync_vendor_with_case(self, status_row: Dict[str, Any]) -> Dict[str, Any]:
        case_ref = status_row.get("case_reference")
        resolved_status = status_row.get("screening_status", "pending")
        case_disp = None
        if case_ref:
            c = self.repo.get_case(case_ref)
            if c:
                case_disp = c.get("current_disposition")
                if case_disp == "False positive":
                    resolved_status = "cleared"
                elif case_disp == "Confirmed match":
                    resolved_status = "blocked"
                elif case_disp == "Escalated" or c.get("status") == "OPEN":
                    if resolved_status != "blocked":
                        resolved_status = "pending"
        out = dict(status_row)
        out["screening_status"] = resolved_status
        out["case_disposition"] = case_disp
        return out

    def get_vendor_status(self, actor: Actor, vendor_id: str) -> Dict[str, Any]:
        require_any_role(actor.roles, READ_ROLES, "get_vendor_status")
        row = self.repo.get_vendor_status(vendor_id)
        if not row:
            raise IntegrationNotFoundError(f"Vendor '{vendor_id}' not found.")
        return self._sync_vendor_with_case(row)

    def check_payment_release(
        self,
        actor: Actor,
        *,
        vendor_id: str,
        payment_id: str = "",
        amount: Optional[float] = None,
        currency: str = "INR",
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, READ_ROLES, "check_payment_release")
        now_iso = datetime.now(timezone.utc).isoformat()
        row = self.repo.get_vendor_status(vendor_id)
        if not row:
            return {
                "vendor_id": vendor_id,
                "payment_id": payment_id,
                "status": "pending",
                "case_reference": None,
                "case_disposition": None,
                "reason": "Fail-safe hold: vendor has not yet been screened via integration middleware.",
                "checked_at": now_iso,
            }

        synced = self._sync_vendor_with_case(row)
        status = synced["screening_status"]
        case_ref = synced.get("case_reference")
        case_disp = synced.get("case_disposition")
        if status == "cleared":
            reason = f"Cleared ({case_disp or synced.get('hit_tier') or 'NO_MATCH'})"
        elif status == "blocked":
            reason = f"Payment blocked due to {case_disp or synced.get('hit_tier')} (case {case_ref})"
        else:
            reason = f"Payment held pending compliance review (case {case_ref or 'pending'})"

        return {
            "vendor_id": vendor_id,
            "payment_id": payment_id,
            "status": status,
            "case_reference": case_ref,
            "case_disposition": case_disp,
            "reason": reason,
            "checked_at": now_iso,
        }

    def list_dlq(self, actor: Actor, status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        require_any_role(actor.roles, READ_ROLES, "list_integration_dlq")
        return self.repo.list_dlq_entries(status=status, limit=limit)

    def replay_dlq(self, actor: Actor, dlq_id: str) -> Dict[str, Any]:
        require_any_role(actor.roles, SCREEN_ROLES, "replay_integration_dlq")
        item = self.repo.get_dlq_entry(dlq_id)
        if not item:
            raise IntegrationNotFoundError(f"DLQ entry '{dlq_id}' not found.")
        payload = json.loads(item["payload_json"])
        self.outbound.push_vendor_status(payload)
        now_iso = datetime.now(timezone.utc).isoformat()
        updated = self.repo.mark_dlq_replayed(dlq_id, now_iso)
        self.repo.append_integration_event_log(
            {
                "source_system": item["source_system"],
                "event_id": item["event_id"],
                "idempotency_key": item["idempotency_key"],
                "vendor_id": item["vendor_id"],
                "event_type": item["event_type"],
                "delivery_status": "REPLAYED",
                "attempts": int(item.get("attempts") or 0) + 1,
                "case_reference": payload.get("case_reference"),
                "details": {"dlq_id": dlq_id, "replayed_by": actor.user_id},
            }
        )
        return updated or item

    def build_reconciliation_report(
        self,
        actor: Actor,
        source_system: Optional[str] = None,
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, READ_ROLES, "integration_reconciliation")
        events = self.repo.list_integration_event_logs(source_system=source_system, limit=1000)
        vendors = self.repo.list_vendor_statuses(limit=1000)
        if source_system:
            target = source_system.strip().upper()
            vendors = [v for v in vendors if v.get("source_system") == target]
        dlq_items = self.repo.list_dlq_entries(limit=1000)
        if source_system:
            target = source_system.strip().upper()
            dlq_items = [d for d in dlq_items if d.get("source_system") == target]

        synced_vendors = [self._sync_vendor_with_case(v) for v in vendors]
        status_counts = {"cleared": 0, "pending": 0, "blocked": 0}
        for v in synced_vendors:
            st = v.get("screening_status", "pending")
            status_counts[st] = status_counts.get(st, 0) + 1

        open_dlq = [d for d in dlq_items if d.get("status") == "DEAD_LETTER"]
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source_system_filter": source_system or "ALL",
            "total_events_logged": len(events),
            "delivered_count": sum(1 for e in events if e.get("delivery_status") in ("DELIVERED", "DELIVERED_AFTER_RETRY", "REPLAYED")),
            "dead_lettered_events": sum(1 for e in events if e.get("delivery_status") == "DEAD_LETTERED"),
            "open_dlq_count": len(open_dlq),
            "vendor_count": len(synced_vendors),
            "vendor_status_counts": status_counts,
            "open_dlq_ids": [d["dlq_id"] for d in open_dlq],
            "vendors": synced_vendors,
        }
