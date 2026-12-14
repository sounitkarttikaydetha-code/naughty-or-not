"""In-app inbox alert notifier."""
from typing import Any, Dict, List


class InAppInboxNotifier:
    """Stores delivered alert notifications in an in-memory/repo-backed inbox."""

    def __init__(self) -> None:
        self.inbox: List[Dict[str, Any]] = []

    def notify(self, alert: Dict[str, Any]) -> None:
        self.inbox.append(dict(alert))
