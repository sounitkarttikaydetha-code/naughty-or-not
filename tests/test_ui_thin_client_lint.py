"""Import-lint & transport mode tests for the Streamlit thin client."""
import ast
from pathlib import Path
from unittest.mock import MagicMock

from canary.interfaces.ui.api_client import CanaryAPIClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_UI_PREFIXES = (
    "modules",
    "canary.domain",
    "canary.application",
    "canary.adapters",
    "sqlite3",
    "psycopg",
    "psycopg2",
    "sqlalchemy",
    "alembic",
)


def _extract_imports(py_path: Path):
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    mods = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mods.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.append(node.module)
    return mods


def test_ui_files_have_no_business_logic_imports():
    """Enforce zero business logic or direct DB imports in Streamlit UI files."""
    ui_files = [
        PROJECT_ROOT / "app" / "app.py",
        PROJECT_ROOT / "app" / "main.py",
        PROJECT_ROOT / "app" / "about.py",
    ] + list((PROJECT_ROOT / "canary" / "interfaces" / "ui").rglob("*.py"))

    violations = []
    for fpath in ui_files:
        assert fpath.is_file(), f"Missing UI file: {fpath}"
        for mod in _extract_imports(fpath):
            for prefix in FORBIDDEN_UI_PREFIXES:
                if mod == prefix or mod.startswith(prefix + "."):
                    violations.append((str(fpath.relative_to(PROJECT_ROOT)), mod))

    assert not violations, f"Forbidden business-logic imports found in UI: {violations}"


def test_api_client_desktop_mode_in_process():
    """Verify desktop mode calls FastAPI app in-process without HTTP server."""
    client = CanaryAPIClient(mode="desktop")
    assert client.mode == "desktop"
    health = client.health()
    assert health["status"] == "UP"
    assert "engine_version" in health
    assert "list_dates" in health


def test_api_client_server_mode_uses_http(monkeypatch):
    """Verify server mode configures httpx client against CANARY_API_URL."""
    monkeypatch.setenv("DEPLOYMENT_MODE", "server")
    monkeypatch.setenv("CANARY_API_URL", "http://canary-api.internal:8000")
    monkeypatch.setenv("CANARY_BEARER_TOKEN", "test-token")

    client = CanaryAPIClient()
    assert client.mode == "server"
    assert client.base_url == "http://canary-api.internal:8000"

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.headers = {"content-type": "application/json"}
    fake_resp.json.return_value = {"status": "UP", "engine_version": "2.0.1-canary.2", "list_dates": {}}

    fake_http = MagicMock()
    fake_http.request.return_value = fake_resp
    client._client = fake_http

    res = client.health()
    assert res["status"] == "UP"
    fake_http.request.assert_called_once()
    call_args, call_kwargs = fake_http.request.call_args
    assert call_args == ("GET", "/health")
    assert call_kwargs["headers"]["Authorization"] == "Bearer test-token"
