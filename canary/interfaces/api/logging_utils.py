"""Structured JSON stdout logging utilities (zero personal data / query text)."""
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, Optional


def hash_actor(user_id: str) -> str:
    """One-way truncated SHA-256 hash so raw user identifiers are never logged to stdout."""
    return hashlib.sha256((user_id or "anonymous").encode("utf-8")).hexdigest()[:12]


def emit_json_log(
    event: str,
    level: str = "INFO",
    *,
    request_id: Optional[str] = None,
    method: Optional[str] = None,
    path: Optional[str] = None,
    status: Optional[int] = None,
    duration_ms: Optional[float] = None,
    actor_id: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Write a single structured JSON line to stdout without personal or counterparty data."""
    payload: Dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "level": level.upper(),
        "event": event,
        "pid": os.getpid(),
        "mode": os.environ.get("DEPLOYMENT_MODE", "desktop").lower(),
    }
    if request_id:
        payload["request_id"] = request_id
    if method:
        payload["method"] = method
    if path:
        payload["path"] = path
    if status is not None:
        payload["status"] = int(status)
    if duration_ms is not None:
        payload["duration_ms"] = round(float(duration_ms), 2)
    if actor_id:
        payload["actor_hash"] = hash_actor(actor_id)
    if extra:
        payload.update(extra)

    try:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except OSError:
        pass
    return payload
