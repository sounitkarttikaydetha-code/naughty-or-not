"""
Mock SAP S/4HANA & Ariba Middleware Endpoint Adapter (localhost / in-memory mock only).
No real company tenant, ERP endpoint, or external network connection is ever made.
"""
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional


class MockSAPAribaMiddlewareServer:
    """
    Lightweight local HTTP server simulating the Group Integration Middleware
    receiving outbound vendor-status updates for SAP S/4HANA & Ariba.
    Supports scripted transient 503 failures to verify retries & DLQ.
    """

    def __init__(self, fail_next_n: int = 0):
        self.fail_next_n = int(fail_next_n)
        self.received_updates: List[Dict[str, Any]] = []
        self.request_count = 0
        self._lock = threading.Lock()
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length > 0 else b"{}"
                with parent._lock:
                    parent.request_count += 1
                    if parent.fail_next_n > 0:
                        parent.fail_next_n -= 1
                        body = json.dumps({"error": "Simulated transient middleware 503"}).encode("utf-8")
                        self.send_response(503)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    payload = json.loads(raw.decode("utf-8"))
                    parent.received_updates.append(payload)
                    body = json.dumps(
                        {"accepted": True, "vendor_id": payload.get("vendor_id")}
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self._httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def start(self) -> "MockSAPAribaMiddlewareServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


class MockMiddlewareOutboundAdapter:
    """
    Middleware outbound transport supporting either:
    - a local MockSAPAribaMiddlewareServer HTTP endpoint on 127.0.0.1, OR
    - an in-memory delivery collector for fast in-process calls.
    """

    def __init__(self, endpoint_url: Optional[str] = None, timeout_seconds: float = 2.0):
        self.endpoint_url = endpoint_url
        self.timeout_seconds = float(timeout_seconds)
        self.fail_next_n = 0
        self.delivered_messages: List[Dict[str, Any]] = []

    def push_vendor_status(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self.endpoint_url:
            if not (
                self.endpoint_url.startswith("http://127.0.0.1:")
                or self.endpoint_url.startswith("http://localhost:")
            ):
                raise ValueError(
                    "Safety guard: MockMiddlewareOutboundAdapter allows localhost mock URLs only."
                )
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                f"{self.endpoint_url.rstrip('/')}/webhooks/middleware/vendor-status",
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                    raw = resp.read().decode("utf-8")
                    parsed = json.loads(raw) if raw else {"accepted": True}
                    self.delivered_messages.append(payload)
                    return parsed
            except urllib.error.HTTPError as exc:
                raise RuntimeError(f"Mock middleware HTTP {exc.code}") from exc

        if self.fail_next_n > 0:
            self.fail_next_n -= 1
            raise RuntimeError("Simulated in-memory transient middleware outage")

        self.delivered_messages.append(payload)
        return {"accepted": True, "vendor_id": payload.get("vendor_id")}
