"""Central list refresh & atomic index swap worker for multi-worker Canary deployments."""
import argparse
import hashlib
import json
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import httpx

from canary.interfaces.api.logging_utils import emit_json_log


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def read_active_generation(shared_root: Path) -> Optional[Dict[str, Any]]:
    """Read the currently active index generation pointer if present."""
    pointer = Path(shared_root) / "active_generation.json"
    if not pointer.is_file():
        return None
    try:
        return json.loads(pointer.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp, target)


def run_central_refresh_once(
    shared_root: Path,
    *,
    source_data_dir: Optional[Path] = None,
    download_fn: Optional[Callable[[Path], Dict[str, Any]]] = None,
    worker_reload_urls: Optional[List[str]] = None,
    admin_bearer_token: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Download/validate lists into a new generation directory, build the index,
    atomically swap active_generation.json, and signal API workers to reload.
    Active searches keep running on the previous generation until the atomic swap.
    """
    shared_root = Path(shared_root)
    gen_id = f"gen_{int(time.time() * 1000)}"
    staging_dir = shared_root / "generations" / f".staging_{gen_id}"
    final_dir = shared_root / "generations" / gen_id
    staging_dir.mkdir(parents=True, exist_ok=True)

    emit_json_log("central_refresh_started", extra={"generation": gen_id})

    # 1. Populate/validate lists in staging_dir
    if download_fn is not None:
        meta = download_fn(staging_dir)
    else:
        src_dir = Path(source_data_dir or os.environ.get("CANARY_SEED_DATA_DIR") or (Path.cwd() / "data"))
        raw_dst = staging_dir / "raw"
        raw_dst.mkdir(parents=True, exist_ok=True)
        for sub in ("raw", "india", "aviation", "fatf"):
            cand = src_dir / sub
            if cand.is_dir():
                shutil.copytree(cand, staging_dir / sub, dirs_exist_ok=True)
        cache_src = src_dir.parent / "cache"
        if cache_src.is_dir():
            shutil.copytree(cache_src, staging_dir / "cache", dirs_exist_ok=True)
        idx_src = src_dir.parent / "raw_index.db"
        if not idx_src.is_file():
            idx_src = src_dir / "raw_index.db"
        if idx_src.is_file():
            shutil.copy2(idx_src, staging_dir / "raw_index.db")

        # Validate & warm PythonEngine index against staging_dir
        prev_data = os.environ.get("NAUGHTY_DATA_DIR")
        prev_cache = os.environ.get("NAUGHTY_CACHE_DIR")
        try:
            os.environ["NAUGHTY_DATA_DIR"] = str(staging_dir)
            os.environ["NAUGHTY_CACHE_DIR"] = str(staging_dir / "cache")
            from modules.engine.engine import PythonEngine
            eng = PythonEngine(data_dir=staging_dir / "raw")
            health = eng.health()
            meta = {"healthy": bool(health.get("healthy")), "lists": health.get("lists", {})}
        finally:
            if prev_data is None:
                os.environ.pop("NAUGHTY_DATA_DIR", None)
            else:
                os.environ["NAUGHTY_DATA_DIR"] = prev_data
            if prev_cache is None:
                os.environ.pop("NAUGHTY_CACHE_DIR", None)
            else:
                os.environ["NAUGHTY_CACHE_DIR"] = prev_cache

    # 2. Compute generation manifest & checksums before atomic promotion
    checksums: Dict[str, str] = {}
    for f in sorted(staging_dir.rglob("*")):
        if f.is_file():
            checksums[str(f.relative_to(staging_dir)).replace("\\", "/")] = _sha256_file(f)

    manifest = {
        "generation": gen_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "index_dir": str(final_dir),
        "meta": meta,
        "file_count": len(checksums),
        "checksums": checksums,
    }
    _atomic_write_json(staging_dir / "manifest.json", manifest)

    # 3. Promote staging -> final generation dir, then atomically swap pointer
    if final_dir.exists():
        shutil.rmtree(final_dir)
    os.replace(staging_dir, final_dir)

    pointer_payload = {
        "generation": gen_id,
        "index_dir": str(final_dir),
        "raw_dir": str(final_dir / "raw"),
        "cache_dir": str(final_dir / "cache"),
        "raw_index_db": str(final_dir / "raw_index.db"),
        "updated_at": manifest["created_at"],
    }
    _atomic_write_json(shared_root / "active_generation.json", pointer_payload)

    # 4. Signal API workers to reload
    reloaded_workers: List[Dict[str, Any]] = []
    headers = {"Authorization": f"Bearer {admin_bearer_token}"} if admin_bearer_token else {}
    for url in worker_reload_urls or []:
        try:
            r = httpx.post(f"{url.rstrip('/')}/api/v1/admin/reload-index", headers=headers, timeout=5.0)
            reloaded_workers.append({"url": url, "status_code": r.status_code})
        except Exception as exc:
            reloaded_workers.append({"url": url, "error": str(exc)})

    emit_json_log(
        "central_refresh_completed",
        extra={"generation": gen_id, "file_count": len(checksums), "workers_signaled": len(reloaded_workers)},
    )
    return {
        "generation": gen_id,
        "pointer": pointer_payload,
        "reloaded_workers": reloaded_workers,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Canary Central List Refresh Worker")
    parser.add_argument("--shared-dir", default=os.environ.get("CANARY_SHARED_INDEX_DIR", "/var/lib/clearance-check/shared"))
    parser.add_argument("--once", action="store_true", help="Run one refresh cycle and exit")
    parser.add_argument("--interval", type=int, default=int(os.environ.get("CANARY_REFRESH_INTERVAL_SECONDS", "3600")))
    args = parser.parse_args()

    urls = [u.strip() for u in os.environ.get("CANARY_WORKER_URLS", "").split(",") if u.strip()]
    token = os.environ.get("CANARY_ADMIN_TOKEN")
    while True:
        run_central_refresh_once(
            Path(args.shared_dir),
            worker_reload_urls=urls,
            admin_bearer_token=token,
        )
        if args.once:
            break
        time.sleep(max(60, args.interval))


if __name__ == "__main__":
    main()
