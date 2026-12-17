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
    max_redirects: int = 5,
) -> requests.Response:
    """Download an https:// URL via requests with TLS verification, redirect domain checks, and 403 User-Agent fallback."""
    from urllib.parse import urljoin

    def _fetch_with_redirect_check(target_url: str, req_hdrs: Dict[str, str]) -> requests.Response:
        cur = target_url
        for _ in range(max_redirects + 1):
            if not is_allowed_https_url(cur, allowed_domains=allowed_domains):
                raise ValueError(f"Disallowed URL scheme or domain: {cur}")
            resp = requests.get(
                cur,
                headers=req_hdrs,
                timeout=timeout,
                stream=stream,
                verify=True,
                allow_redirects=False,
            )
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("Location", "")
                resp.close()
                if not loc:
                    raise ValueError(f"Redirect without Location header from {cur}")
                next_url = urljoin(cur, loc)
                if not is_allowed_https_url(next_url, allowed_domains=allowed_domains):
                    raise ValueError(f"Redirect domain rejected: '{next_url}' not in allowed_domains")
                cur = next_url
                continue
            return resp
        raise ValueError(f"Too many redirects ({max_redirects}) for {target_url}")

    req_headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if headers:
        req_headers.update(headers)

    resp = _fetch_with_redirect_check(url, req_headers)
    if resp.status_code == 403:
        resp.close()
        fb_headers = dict(req_headers)
        fb_headers["User-Agent"] = BROWSER_USER_AGENT
        resp = _fetch_with_redirect_check(url, fb_headers)
    resp.raise_for_status()
    return resp
