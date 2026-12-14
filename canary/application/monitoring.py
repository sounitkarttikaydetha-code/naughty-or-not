"""Monitoring & Alerting Application Service (Part G)."""
import re
from typing import Any, Dict, Iterable, List, Optional, Protocol, Set

from canary.application.identity.roles import COMPLIANCE_ROLES, READ_ROLES, SCREEN_ROLES, require_any_role
from canary.application.ports import ScreeningPort
from canary.domain.models import Actor


class NotifierPort(Protocol):
    def notify(self, alert: Dict[str, Any]) -> None: ...


class MonitoringRepositoryPort(Protocol):
    def save_counterparty(
        self,
        name: str,
        owner: str,
        review_date: str,
        query_type: str = "organisation",
        identifiers: Optional[List[str]] = None,
    ) -> Dict[str, Any]: ...
    def list_counterparties(self) -> List[Dict[str, Any]]: ...
    def update_counterparty_baseline(
        self,
        counterparty_id: int,
        last_tier: str,
        last_record_id: str,
        last_score: float,
    ) -> None: ...
    def create_alert_if_new(self, alert: Dict[str, Any]) -> Optional[Dict[str, Any]]: ...
    def list_alerts(self, status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]: ...


def _tokens(text: str) -> Set[str]:
    return {t for t in re.findall(r"[a-z0-9]{3,}", (text or "").lower())}


def is_counterparty_affected(
    counterparty: Dict[str, Any],
    changed_records: Iterable[Dict[str, Any]],
) -> bool:
    """
    Determine whether a saved counterparty could be affected by a set of changed list records.
    Checks identifier overlap or significant token overlap to avoid re-screening unaffected entities.
    """
    cp_ids = {str(x).strip().lower() for x in (counterparty.get("identifiers") or []) if str(x).strip()}
    cp_toks = _tokens(counterparty.get("name", ""))
    if not cp_toks and not cp_ids:
        return False

    for rec in changed_records:
        rec_ids = {str(x).strip().lower() for x in (rec.get("identifiers") or []) if str(x).strip()}
        if rec.get("record_id"):
            rec_ids.add(str(rec["record_id"]).strip().lower())
        if cp_ids and rec_ids and (cp_ids & rec_ids):
            return True

        rec_text = " ".join(
            [str(rec.get("primary_name") or "")] + [str(a) for a in (rec.get("aliases") or [])]
        )
        rec_toks = _tokens(rec_text)
        if cp_toks and rec_toks and (cp_toks & rec_toks):
            return True
    return False


class MonitoringService:
    """Registers counterparties and incrementally re-screens only affected ones on list change."""

    def __init__(
        self,
        repo: MonitoringRepositoryPort,
        screening_port: ScreeningPort,
        notifiers: Optional[List[NotifierPort]] = None,
    ) -> None:
        self._repo = repo
        self._screening = screening_port
        self._notifiers: List[NotifierPort] = list(notifiers or [])

    def add_notifier(self, notifier: NotifierPort) -> None:
        self._notifiers.append(notifier)

    def register_counterparty(
        self,
        actor: Actor,
        name: str,
        owner: str,
        review_date: str,
        query_type: str = "organisation",
        identifiers: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        require_any_role(actor.roles, SCREEN_ROLES, "register_counterparty")
        return self._repo.save_counterparty(
            name=name,
            owner=owner,
            review_date=review_date,
            query_type=query_type,
            identifiers=identifiers or [],
        )

    def list_counterparties(self, actor: Actor) -> List[Dict[str, Any]]:
        require_any_role(actor.roles, READ_ROLES, "list_counterparties")
        return self._repo.list_counterparties()

    def list_alerts(self, actor: Actor, status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        require_any_role(actor.roles, READ_ROLES, "list_alerts")
        return self._repo.list_alerts(status=status, limit=limit)

    def rescreen_on_list_change(
        self,
        actor: Actor,
        source_id: str,
        list_change_id: str,
        changed_records: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Re-screen ONLY saved counterparties affected by `changed_records`.
        Raises deduplicated alerts only when result is new or changed.
        """
        require_any_role(actor.roles, COMPLIANCE_ROLES, "rescreen_on_list_change")
        all_cps = self._repo.list_counterparties()
        affected = [cp for cp in all_cps if is_counterparty_affected(cp, changed_records)]

        raised_alerts: List[Dict[str, Any]] = []
        skipped_unchanged = 0
        for cp in affected:
            res = self._screening.screen_entity(
                cp["name"],
                query_type=cp.get("query_type", "organisation"),
                identifiers=cp.get("identifiers") or None,
            )
            new_tier = str(res.get("overall_tier") or "NO_MATCH")
            new_rec_id = str(res.get("top_source_id") or "")
            new_score = float(res.get("max_score") or 0.0)
            prev_tier = str(cp.get("last_tier") or "NO_MATCH")
            prev_rec_id = str(cp.get("last_record_id") or "")

            changed = (new_tier != prev_tier) or (new_rec_id != prev_rec_id and new_tier != "NO_MATCH")
            if not changed or new_tier == "NO_MATCH":
                skipped_unchanged += 1
                continue

            # Deduplicate per counterparty + list_change + record + new_tier (no alert storms)
            dedup_key = f"{cp['id']}:{source_id}:{list_change_id}:{new_rec_id}:{new_tier}"
            alert_payload = {
                "counterparty_id": cp["id"],
                "counterparty_name": cp["name"],
                "owner": cp.get("owner", ""),
                "source_id": source_id,
                "list_change_id": list_change_id,
                "record_id": new_rec_id,
                "previous_tier": prev_tier,
                "new_tier": new_tier,
                "score": new_score,
                "dedup_key": dedup_key,
            }
            created = self._repo.create_alert_if_new(alert_payload)
            if created is not None:
                self._repo.update_counterparty_baseline(cp["id"], new_tier, new_rec_id, new_score)
                raised_alerts.append(created)
                for notifier in self._notifiers:
                    notifier.notify(created)
            else:
                skipped_unchanged += 1

        return {
            "source_id": source_id,
            "list_change_id": list_change_id,
            "total_counterparties": len(all_cps),
            "affected_screened": len(affected),
            "skipped_unaffected": len(all_cps) - len(affected),
            "skipped_unchanged": skipped_unchanged,
            "alerts_raised": len(raised_alerts),
            "alerts": raised_alerts,
        }
