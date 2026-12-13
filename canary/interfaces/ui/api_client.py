"""Thin HTTP / in-process API client for the Streamlit UI."""
import os
from typing import Any, Dict, List, Optional


class APIError(Exception):
    """Raised when the Canary API returns a non-2xx problem-details response."""

    def __init__(self, status_code: int, code: str, detail: str, payload: Optional[Dict[str, Any]] = None):
        super().__init__(detail)
        self.status_code = status_code
        self.code = code
        self.detail = detail
        self.payload = payload or {}


class CanaryAPIClient:
    """
    Transport client over /api/v1.
    - Desktop mode (default): calls FastAPI app in-process via Starlette TestClient.
    - Server mode (DEPLOYMENT_MODE=server or CANARY_API_URL set): calls API over HTTP via httpx.
    """

    def __init__(
        self,
        mode: Optional[str] = None,
        base_url: Optional[str] = None,
        bearer_token: Optional[str] = None,
    ) -> None:
        env_url = (base_url or os.environ.get("CANARY_API_URL") or "").strip()
        env_mode = (mode or os.environ.get("DEPLOYMENT_MODE") or "").strip().lower()
        if env_mode == "server" or (env_url and env_mode != "desktop"):
            self.mode = "server"
            self.base_url = (env_url or "http://127.0.0.1:8000").rstrip("/")
        else:
            self.mode = "desktop"
            self.base_url = ""
        self.bearer_token = bearer_token or os.environ.get("CANARY_BEARER_TOKEN") or ""
        self._client = None

    def _get_client(self):
        if self._client is not None:
            return self._client
        if self.mode == "server":
            import httpx
            self._client = httpx.Client(base_url=self.base_url, timeout=60.0)
        else:
            from starlette.testclient import TestClient
            from canary.interfaces.api.app import app
            self._client = TestClient(app)
        return self._client

    def _headers(self) -> Dict[str, str]:
        if self.bearer_token:
            return {"Authorization": f"Bearer {self.bearer_token}"}
        return {}

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = dict(kwargs.pop("headers", {}) or {})
        headers.update(self._headers())
        client = self._get_client()
        resp = client.request(method, path, headers=headers, **kwargs)
        if resp.status_code >= 400:
            try:
                data = resp.json()
            except Exception:
                data = {"detail": resp.text or f"HTTP {resp.status_code}", "code": f"HTTP_{resp.status_code}"}
            raise APIError(
                status_code=resp.status_code,
                code=str(data.get("code") or f"HTTP_{resp.status_code}"),
                detail=str(data.get("detail") or f"Request failed ({resp.status_code})"),
                payload=data,
            )
        ctype = resp.headers.get("content-type", "")
        if "application/pdf" in ctype or "spreadsheetml" in ctype:
            return resp.content
        return resp.json()

    def health(self) -> Dict[str, Any]:
        return self._request("GET", "/health")

    def bootstrap(self) -> Dict[str, Any]:
        return self._request("GET", "/api/v1/ui/bootstrap")

    def acknowledge(self, app_version: str) -> Dict[str, Any]:
        return self._request("POST", "/api/v1/ui/acknowledgements", json={"app_version": app_version})

    def update_setting(self, key: str, value: str) -> Dict[str, Any]:
        return self._request("POST", "/api/v1/ui/settings", json={"key": key, "value": value})

    def list_sources(self) -> Dict[str, Any]:
        return self._request("GET", "/api/v1/sources")

    def refresh_sources(self) -> Dict[str, Any]:
        return self._request("POST", "/api/v1/sources/refresh")

    def import_source_file(self, source_id: str, raw_bytes: bytes, filename: str) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"/api/v1/sources/{source_id}/import",
            files={"file": (filename, raw_bytes, "application/octet-stream")},
        )

    def confirm_source_check(self, action: str, note: str = "") -> Dict[str, Any]:
        return self._request("POST", "/api/v1/sources/confirm-check", json={"action": action, "note": note})

    def screen(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", "/api/v1/screen", json=payload)

    def check_country(self, country: str = "", iso_code: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"country": country}
        if iso_code:
            body["iso_code"] = iso_code
        return self._request("POST", "/api/v1/country", json=body)

    def create_ownership(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", "/api/v1/ownership", json=payload)

    def import_ownership_file(self, raw_bytes: bytes, filename: str) -> Dict[str, Any]:
        return self._request(
            "POST",
            "/api/v1/ownership/import",
            files={"file": (filename, raw_bytes, "application/octet-stream")},
        )

    def get_record(self, source: str, record_id: str, include_sections: bool = True) -> Dict[str, Any]:
        return self._request(
            "GET",
            f"/api/v1/records/{source}/{record_id}",
            params={"include_sections": str(include_sections).lower()},
        )

    def text_search(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", "/api/v1/search", json=payload)

    def save_manual_check(
        self,
        entity_name: str,
        source: str,
        result: str,
        comment: str = "",
        report_file_name: str = "",
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            "/api/v1/manual-checks",
            json={
                "entity_name": entity_name,
                "source": source,
                "result": result,
                "comment": comment,
                "report_file_name": report_file_name,
            },
        )

    def list_manual_checks(self, entity_name: Optional[str] = None, limit: int = 50) -> Dict[str, Any]:
        params: Dict[str, Any] = {"limit": limit}
        if entity_name:
            params["entity_name"] = entity_name
        return self._request("GET", "/api/v1/manual-checks", params=params)

    def download_pdf(self, payload: Dict[str, Any]) -> bytes:
        return self._request("POST", "/api/v1/reports/pdf", json=payload)

    def download_excel(self, payload: Dict[str, Any]) -> bytes:
        return self._request("POST", "/api/v1/reports/excel", json=payload)
