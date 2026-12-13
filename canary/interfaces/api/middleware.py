"""API middleware for request size limits, rate limiting, and mandatory metadata headers."""
import os
import threading
import time
from collections import defaultdict, deque
from typing import Callable, Deque, Dict, Optional

from fastapi import Request
from fastapi.responses import JSONResponse


class SlidingWindowRateLimiter:
    """Thread-safe per-client sliding window rate limiter (60s window)."""

    def __init__(self, max_requests_per_minute: Optional[int] = None) -> None:
        self._override_rpm = max_requests_per_minute
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    @property
    def limit_rpm(self) -> int:
        if self._override_rpm is not None:
            return self._override_rpm
        raw = os.environ.get("CANARY_RATE_LIMIT_RPM", "600")
        try:
            return max(1, int(raw))
        except ValueError:
            return 600

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def set_limit(self, rpm: Optional[int]) -> None:
        with self._lock:
            self._override_rpm = rpm
            self._hits.clear()

    def allow(self, client_key: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - 60.0
        limit = self.limit_rpm
        with self._lock:
            q = self._hits[client_key]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, int(60.0 - (now - q[0])))
                return False, retry_after
            q.append(now)
            return True, 0


def get_max_request_bytes(path: str) -> int:
    if path.startswith("/api/v1/batch/upload"):
        default_bytes = 10 * 1024 * 1024
        raw = os.environ.get("CANARY_MAX_BATCH_BYTES", str(default_bytes))
    else:
        default_bytes = 2 * 1024 * 1024
        raw = os.environ.get("CANARY_MAX_REQUEST_BYTES", str(default_bytes))
    try:
        return max(1024, int(raw))
    except ValueError:
        return default_bytes


def problem_response(
    *,
    status: int,
    title: str,
    detail: str,
    instance: str,
    code: str,
    engine_version: str,
    canary_notice_header: str,
    list_dates_header: str,
    extra_headers: Optional[Dict[str, str]] = None,
) -> JSONResponse:
    headers = {
        "x-engine-version": engine_version,
        "x-list-dates": list_dates_header,
        "x-canary-notice": canary_notice_header,
    }
    if extra_headers:
        headers.update(extra_headers)
    return JSONResponse(
        status_code=status,
        media_type="application/problem+json",
        content={
            "type": "about:blank",
            "title": title,
            "status": status,
            "detail": detail,
            "instance": instance,
            "code": code,
            "engine_version": engine_version,
        },
        headers=headers,
    )
