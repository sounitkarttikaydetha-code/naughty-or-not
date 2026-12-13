"""
Clearance Check Screening Engine Client
Client for querying the local Python screening engine or remote screening service.
"""

import logging
import os
import urllib.parse
import urllib.error
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_singleton_python_engine = None


def get_python_engine(reload: bool = False):
    global _singleton_python_engine
    if _singleton_python_engine is None or reload:
        from modules.engine.engine import PythonEngine
        _singleton_python_engine = PythonEngine()
    return _singleton_python_engine


def reset_python_engine() -> None:
    global _singleton_python_engine
    _singleton_python_engine = None


class ScreeningClient:
    """Client for interacting with the Clearance Check sanctions screening engine."""

    def __init__(self, base_url: Optional[str] = None, timeout: float = 10.0, engine: Optional[str] = None):
        """
        Initialize the screening engine client.

        :param base_url: URL where remote screening service is hosted. Defaults to SCREENING_ENGINE_URL env var or http://localhost:8084.
        :param timeout: Request timeout in seconds.
        :param engine: 'python' (default) or remote service mode. Defaults to ENGINE env var.
        """
        from modules.screening.config import ENGINE
        default_engine = "remote" if base_url else os.getenv("ENGINE", ENGINE)
        self.engine = (engine or default_engine).lower()
        self.base_url = (base_url or os.getenv("SCREENING_ENGINE_URL", "http://localhost:8084")).rstrip("/")
        self.timeout = float(timeout)

    def _make_request(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Helper to make HTTP GET requests and return parsed JSON or unavailable status.
        Never crashes when the screening service is unavailable or times out.
        """
        url = f"{self.base_url}{path}"
        if params:
            clean_params = {k: v for k, v in params.items() if v is not None}
            if clean_params:
                url = f"{url}?{urllib.parse.urlencode(clean_params)}"

        try:
            import requests
            resp = requests.get(
                url,
                headers={"User-Agent": "ClearanceCheck-ScreeningClient/1.0", "Accept": "application/json"},
                timeout=self.timeout,
            )
            status_code = resp.status_code
            raw_body = resp.text
            if raw_body.strip():
                try:
                    data = resp.json()
                    return {
                        "status": "ok",
                        "status_code": status_code,
                        "data": data,
                    }
                except ValueError:
                    return {
                        "status": "ok",
                        "status_code": status_code,
                        "data": raw_body,
                    }
            return {
                "status": "ok",
                "status_code": status_code,
                "data": {},
            }
        except urllib.error.HTTPError as e:
            logger.warning("Screening engine HTTP error on %s: %s", url, e)
            body = ""
            try:
                body = e.read().decode("utf-8")
            except (OSError, UnicodeDecodeError) as decode_err:
                logger.debug("Failed to decode screening engine error body: %s", decode_err)

            return {
                "status": "error",
                "status_code": e.code,
                "error": f"HTTP {e.code}: {e.reason}",
                "body": body,
            }
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            logger.warning("Screening engine unavailable at %s: %s", url, e)
            return {
                "status": "unavailable",
                "status_code": None,
                "error": str(e),
                "url": url,
            }
        except Exception as e:
            logger.error("Unexpected error querying screening engine at %s: %s", url, e)
            return {
                "status": "unavailable",
                "status_code": None,
                "error": f"Unexpected error: {e}",
                "url": url,
            }

    def health(self) -> Dict[str, Any]:
        """Check health of search engine."""
        if self.engine == "python":
            py_h = get_python_engine().health()
            return {
                "status": "ok" if py_h.get("healthy") else "incomplete",
                "healthy": py_h.get("healthy", False),
                "status_code": 200 if py_h.get("healthy") else 503,
                "engine": "python",
                "details": py_h,
            }

        res = self._make_request("/ping")
        if res.get("status") == "ok":
            return {
                "status": "ok",
                "healthy": True,
                "status_code": res.get("status_code"),
                "details": res.get("data"),
            }
        elif res.get("status") == "unavailable":
            return {
                "status": "unavailable",
                "healthy": False,
                "error": res.get("error"),
            }
        return {
            "status": res.get("status", "error"),
            "healthy": False,
            "error": res.get("error", "Unknown health check failure"),
            "status_code": res.get("status_code"),
        }

    def list_info(self) -> Dict[str, Any]:
        """Retrieve loaded lists, record counts, hashes and timestamps."""
        if self.engine == "python":
            py_info = get_python_engine().listinfo()
            return {
                "status": "ok",
                "lists": {
                    "lists": py_info.get("lists", {}),
                    "version": py_info.get("version"),
                    "startedAt": py_info.get("startedAt"),
                    "endedAt": py_info.get("endedAt"),
                },
                "listHashes": py_info.get("listHashes", {}),
                "engine": "python",
            }

        res = self._make_request("/v2/listinfo")
        if res.get("status") == "ok":
            return {
                "status": "ok",
                "lists": res.get("data", {}),
            }
        return {
            "status": "unavailable" if res.get("status") == "unavailable" else "error",
            "lists": {},
            "error": res.get("error"),
        }

    def search(
        self,
        name: str,
        type: Optional[str] = None,
        min_match: float = 0.80,
        **fields: Any,
    ) -> Dict[str, Any]:
        """Screen a name against the search engine."""
        if self.engine == "python":
            source = fields.get("source")
            limit = int(fields.get("limit", 50))
            return get_python_engine().search(
                name=name,
                type=type,
                min_match=min_match,
                source=source,
                limit=limit,
            )

        params = {
            "name": name,
            "minMatch": min_match,
            **fields,
        }
        if type:
            params["type"] = type

        res = self._make_request("/v2/search", params=params)
        if res.get("status") == "ok":
            return {
                "status": "ok",
                "query": {"name": name, "type": type, "minMatch": min_match},
                "results": res.get("data", {}),
            }
        return {
            "status": "unavailable" if res.get("status") == "unavailable" else "error",
            "query": {"name": name, "type": type, "minMatch": min_match},
            "results": {},
            "error": res.get("error"),
        }
