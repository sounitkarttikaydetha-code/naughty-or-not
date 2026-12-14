"""SMTP email alert notifier (for mock/Group SMTP relay only)."""
import smtplib
from email.message import EmailMessage
from typing import Any, Dict, Optional


class SMTPMailNotifier:
    """Sends monitoring alerts via SMTP without sending PII to external clouds."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 1025,
        sender: str = "clearance-check@example.invalid",
        default_recipient: str = "compliance-alerts@example.invalid",
        timeout: float = 5.0,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.sender = sender
        self.default_recipient = default_recipient
        self.timeout = float(timeout)

    def notify(self, alert: Dict[str, Any]) -> None:
        recipient = str(alert.get("owner") or "").strip()
        if "@" not in recipient:
            recipient = self.default_recipient

        msg = EmailMessage()
        msg["Subject"] = (
            f"[Clearance Check Canary] Alert: {alert.get('counterparty_name')} "
            f"({alert.get('previous_tier')} -> {alert.get('new_tier')})"
        )
        msg["From"] = self.sender
        msg["To"] = recipient
        msg.set_content(
            "\n".join([
                f"Counterparty: {alert.get('counterparty_name')}",
                f"Source: {alert.get('source_id')}",
                f"List Change ID: {alert.get('list_change_id')}",
                f"Record ID: {alert.get('record_id')}",
                f"Previous Tier: {alert.get('previous_tier')}",
                f"New Tier: {alert.get('new_tier')}",
                f"Score: {alert.get('score')}",
            ])
        )
        with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as smtp:
            smtp.send_message(msg)
