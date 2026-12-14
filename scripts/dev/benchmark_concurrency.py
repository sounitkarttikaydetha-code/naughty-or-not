"""
Concurrency Benchmark for Canary v2 (1, 10, 25, 50 concurrent users).
Measures median latency (ms), 95th percentile latency (ms), throughput (req/s),
and memory usage (RSS MB), comparing single-process vs multi-worker server mode.
"""
import asyncio
import json
import math
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import psutil

QUERIES = [
    {"query": "Sberbank", "query_type": "organisation"},
    {"query": "Aeroflot", "query_type": "airline"},
    {"query": "Jaipur International Airport Limited", "query_type": "organisation"},
    {"query": "Vladimir Putin", "query_type": "person"},
    {"query": "Gazprom", "query_type": "organisation"},
]


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1))
    return ordered[idx]


async def _run_level(base_url: str, concurrency: int, requests_per_user: int, headers: Dict[str, str]) -> Dict[str, Any]:
    latencies_ms: List[float] = []
    errors = 0

    async with httpx.AsyncClient(base_url=base_url, timeout=60.0) as client:
        # Warmup
        await client.post("/api/v1/screen", json=QUERIES[0], headers=headers)

        async def _worker(worker_idx: int) -> None:
            nonlocal errors
            for j in range(requests_per_user):
                payload = QUERIES[(worker_idx + j) % len(QUERIES)]
                t0 = time.perf_counter()
                try:
                    resp = await client.post("/api/v1/screen", json=payload, headers=headers)
                    if resp.status_code != 200:
                        errors += 1
                except Exception:
                    errors += 1
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        t_start = time.perf_counter()
        await asyncio.gather(*[_worker(i) for i in range(concurrency)])
        total_s = time.perf_counter() - t_start

    total_reqs = concurrency * requests_per_user
    return {
        "concurrent_users": concurrency,
        "total_requests": total_reqs,
        "errors": errors,
        "elapsed_s": round(total_s, 3),
        "median_ms": round(statistics.median(latencies_ms), 2) if latencies_ms else 0.0,
        "p95_ms": round(_percentile(latencies_ms, 0.95), 2) if latencies_ms else 0.0,
        "throughput_rps": round(total_reqs / total_s, 2) if total_s > 0 else 0.0,
    }


def benchmark_target(
    base_url: str,
    label: str,
    *,
    levels: tuple = (1, 10, 25, 50),
    requests_per_user: int = 4,
    headers: Optional[Dict[str, str]] = None,
    memory_mb_fn=None,
) -> Dict[str, Any]:
    hdrs = headers or {}
    results = []
    for c in levels:
        row = asyncio.run(_run_level(base_url, c, requests_per_user, hdrs))
        if memory_mb_fn is not None:
            row["memory_mb"] = round(float(memory_mb_fn()), 2)
        results.append(row)
        print(
            f"[{label}] users={c:2d} | median={row['median_ms']:7.2f} ms | "
            f"p95={row['p95_ms']:7.2f} ms | rps={row['throughput_rps']:6.2f} | "
            f"errors={row['errors']} | mem={row.get('memory_mb', 0):.1f} MB"
        )
    return {"label": label, "levels": results}


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    out = benchmark_target(url, "target")
    print(json.dumps(out, indent=2))
