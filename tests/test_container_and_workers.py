"""
Tests for Part D: Structured JSON Logs (no PII), Metrics, Readiness,
and Central Refresh Worker atomic index swap.
"""
import io
import json
import os
import shutil
import threading
import time
from pathlib import Path
from starlette.testclient import TestClient

from canary.adapters.identity.oidc_client import MockOIDCProvider
from canary.interfaces.api.app import app
from canary.interfaces.api.logging_utils import emit_json_log
from canary.workers.central_refresh import read_active_generation, run_central_refresh_once

PROJECT_ROOT = Path(__file__).resolve().parent.parent
client = TestClient(app)
mock_idp = MockOIDCProvider()


def test_01_structured_json_stdout_log_has_zero_pii(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr("sys.stdout", buf)
    emit_json_log(
        "http_request",
        request_id="req-123",
        method="POST",
        path="/api/v1/screen",
        status=200,
        duration_ms=14.23,
        actor_id="sensitive.person@company.example",
    )
    line = buf.getvalue().strip()
    parsed = json.loads(line)
    assert parsed["event"] == "http_request"
    assert parsed["status"] == 200
    assert "actor_hash" in parsed
    assert "sensitive.person" not in line
    assert "company.example" not in line


def test_02_metrics_and_readiness_endpoints():
    token = mock_idp.issue_token("admin_d", ["Administrator"])
    headers = {"Authorization": f"Bearer {token}"}

    r_ready = client.get("/ready")
    assert r_ready.status_code == 200
    assert r_ready.json()["ready"] is True
    assert "worker_pid" in r_ready.json()

    r_metrics = client.get("/metrics", headers=headers)
    assert r_metrics.status_code == 200
    txt = r_metrics.text
    assert "clearance_check_canary_up 1" in txt
    assert "canary_requests_total" in txt
    assert "canary_index_reloads_total" in txt


def test_03_central_refresh_atomic_swap_while_searches_run(tmp_path, monkeypatch):
    """
    Central refresh builds a new generation in staging while searches continue
    uninterrupted on the old generation, then atomically swaps active_generation.json.
    """
    shared_root = tmp_path / "shared"

    def _fake_download_gen(gen_num: int):
        def _fn(staging: Path):
            (staging / "raw").mkdir(parents=True, exist_ok=True)
            (staging / "cache").mkdir(parents=True, exist_ok=True)
            (staging / "raw" / "version.txt").write_text(f"gen-{gen_num}", encoding="utf-8")
            # Copy real raw_index.db if available or touch placeholder
            src_idx = PROJECT_ROOT / "raw_index.db"
            if src_idx.is_file():
                shutil.copy2(src_idx, staging / "raw_index.db")
            else:
                (staging / "raw_index.db").write_bytes(b"SQLite format 3\x00")
            return {"gen": gen_num}
        return _fn

    res1 = run_central_refresh_once(shared_root, download_fn=_fake_download_gen(1))
    ptr1 = read_active_generation(shared_root)
    assert ptr1 is not None
    assert ptr1["generation"] == res1["generation"]

    # Point adapter at shared_root (preserve env & engine state across test session)
    import canary.interfaces.api.app as api_mod
    for k in ("NAUGHTY_CACHE_DIR", "NAUGHTY_INDEX_DB_PATH", "CANARY_INDEX_DIR"):
        if k in os.environ:
            monkeypatch.setenv(k, os.environ[k])
        else:
            monkeypatch.delenv(k, raising=False)
    prev_gen = api_mod._ENGINE._active_generation
    monkeypatch.setenv("CANARY_SHARED_INDEX_DIR", str(shared_root))
    api_mod._ENGINE._sync_generation()
    assert api_mod._ENGINE.current_generation == res1["generation"]

    # Simulate slow staging build for gen 2 while searches run concurrently on gen 1
    errors = []
    token = mock_idp.issue_token("screener_d", ["Screener"])
    headers = {"Authorization": f"Bearer {token}"}

    def _slow_gen2(staging: Path):
        time.sleep(0.15)
        return _fake_download_gen(2)(staging)

    def _search_loop():
        for _ in range(4):
            r = client.post("/api/v1/screen", json={"query": "Sberbank"}, headers=headers)
            if r.status_code != 200:
                errors.append(r.status_code)
            time.sleep(0.03)

    t = threading.Thread(target=_search_loop)
    t.start()
    res2 = run_central_refresh_once(shared_root, download_fn=_slow_gen2)
    t.join()

    assert not errors
    assert res2["generation"] != res1["generation"]
    # Adapter automatically picks up swapped generation on next ready/search
    r_ready = client.get("/ready")
    assert r_ready.status_code == 200
    assert r_ready.json()["generation"] == res2["generation"]

    # Restore engine state so subsequent tests see the original pinned index
    api_mod._ENGINE._active_generation = prev_gen
    monkeypatch.undo()
    api_mod._ENGINE.reload_index()
