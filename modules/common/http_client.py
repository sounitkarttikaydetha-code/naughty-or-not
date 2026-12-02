"""Shared safe HTTPS client for Sanctions & Regulatory source downloads (Part 4.3)."""

from __future__ import annotations

import logging
from typing import Dict, List, Optional
from urllib.parse import urlparse

import requests

try:
    import truststore
    truststore.inject_into_ssl()
except Exception:
    pass

logger = logging.getLogger(__name__)

USER_AGENT = "ClearanceCheck/1.2 (+https://github.com/sounitkarttikaydetha-code/naughty-or-not)"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def is_allowed_https_url(url: str, allowed_domains: Optional[List[str]] = None) -> bool:
    """Allow https:// URLs (and http:// only for loopback test servers); reject file:// and other schemes."""
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    if scheme != "https":
        if not (scheme == "http" and host in ("127.0.0.1", "localhost", "::1")):
            return False
    if allowed_domains:
        return any(host == d.lower() or host.endswith("." + d.lower()) for d in allowed_domains)
    return True


def safe_http_get(
    url: str,
    allowed_domains: Optional[List[str]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 25,
    stream: bool = False,
) -> requests.Response:
    """Download an https:// URL via requests with TLS verification and 403 User-Agent fallback."""
    if not is_allowed_https_url(url, allowed_domains=allowed_domains):
        raise ValueError(f"Disallowed URL scheme or domain: {url}")

    req_headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if headers:
        req_headers.update(headers)

    resp = requests.get(url, headers=req_headers, timeout=timeout, stream=stream, verify=True)
    if resp.status_code == 403:
        resp.close()
        fb_headers = dict(req_headers)
        fb_headers["User-Agent"] = BROWSER_USER_AGENT
        resp = requests.get(url, headers=fb_headers, timeout=timeout, stream=stream, verify=True)
    resp.raise_for_status()
    return resp
