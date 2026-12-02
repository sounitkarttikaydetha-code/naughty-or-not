"""
Measure peak process-tree working set memory (50 ms polling) across 5 runs each for:
1. 20 slowest queries (reviews/t21_profile_queries.json)
2. Full local seed/index refresh
3. 25-hit PDF report with full records
Runs against the packaged bundle (_internal) in isolated temp LOCALAPPDATA.
Saves output to reviews/t21_peak_memory.json.
"""

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent.parent
INTERNAL_DIR = ROOT / "dist" / "NaughtyOrNot" / "_internal"
BUNDLE_DIR = ROOT / "dist" / "NaughtyOrNot"
OUT_PATH = ROOT / "reviews" / "t21_peak_memory.json"

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


_kernel32 = ctypes.windll.kernel32
_psapi = ctypes.windll.psapi


def _process_tree_working_set_mb(root_pid: int) -> float:
    """Return total WorkingSetSize in MB for root_pid and all descendant processes."""
    children_map = {}
    snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == -1:
        return 0.0
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = _kernel32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            children_map.setdefault(pe.th32ParentProcessID, []).append(pe.th32ProcessID)
            ok = _kernel32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        _kernel32.CloseHandle(snap)

    pids = []
    queue = [root_pid]
    seen = set()
    while queue:
        p = queue.pop(0)
        if p in seen:
            continue
        seen.add(p)
        pids.append(p)
        queue.extend(children_map.get(p, []))

    total_bytes = 0
    for pid in pids:
        h = _kernel32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
        if not h:
            continue
        try:
            pmc = PROCESS_MEMORY_COUNTERS_EX()
            pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS_EX)
            if _psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                total_bytes += pmc.WorkingSetSize
        finally:
            _kernel32.CloseHandle(h)
    return total_bytes / (1024.0 * 1024.0)


def _run_sampled(code: str, tmp_local: Path) -> dict:
    env = os.environ.copy()
    env["LOCALAPPDATA"] = str(tmp_local)
    env["NAUGHTY_DATA_DIR"] = str(tmp_local / "ClearanceCheck")
    env["ENGINE"] = "python"
    env["PYTHONPATH"] = str(INTERNAL_DIR) + os.pathsep + str(ROOT)

    t0 = time.perf_counter()
    proc = subprocess.Popen(
        [sys.executable, "-c", code],
        env=env,
        cwd=str(BUNDLE_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    peak_mb = 0.0
    samples = 0
    while proc.poll() is None:
        ws = _process_tree_working_set_mb(proc.pid)
        if ws > peak_mb:
            peak_mb = ws
        samples += 1
        time.sleep(0.05)
    out, err = proc.communicate(timeout=30)
    elapsed_s = time.perf_counter() - t0
    if proc.returncode != 0:
        raise RuntimeError(f"Workload failed ({proc.returncode}): {err}\n{out}")
    return {
        "peak_working_set_mb": round(peak_mb, 2),
        "elapsed_s": round(elapsed_s, 3),
        "samples": samples,
    }


def _stats(rows: list) -> dict:
    peaks = [r["peak_working_set_mb"] for r in rows]
    times = [r["elapsed_s"] for r in rows]
    return {
        "runs": rows,
        "peak_mb_min": round(min(peaks), 2),
        "peak_mb_median": round(statistics.median(peaks), 2),
        "peak_mb_max": round(max(peaks), 2),
        "elapsed_s_median": round(statistics.median(times), 3),
    }


def main() -> int:
    queries_file = ROOT / "reviews" / "t21_profile_queries.json"
    q_data = json.loads(queries_file.read_text(encoding="utf-8"))
    if isinstance(q_data, list):
        queries = q_data[:20]
    else:
        queries = (q_data.get("slowest_10", []) + q_data.get("representative_10", []))[:20]

    code_queries = f"""
import json
from modules.engine.engine import PythonEngine
from modules.india.client import IndiaClient
from modules.screening.tiering import screen_query_all_lists

eng = PythonEngine()
ic = IndiaClient()
queries = {json.dumps(queries)}
for q in queries:
    if isinstance(q, list):
        q_text, q_type = q[1], q[2]
    elif isinstance(q, dict):
        q_text, q_type = q["query"], q.get("type", "Organization")
    else:
        q_text, q_type = str(q), "Organization"
    screen_query_all_lists(q_text, client=eng, query_type=q_type, enable_transliteration=True)
    ic.screen(q_text, search_type=q_type.upper())
"""

    code_refresh = """
from modules.common.list_updater import ensure_text_search_index
from modules.common.records_store import populate_records_cache
populate_records_cache(force=True)
ensure_text_search_index()
"""

    code_pdf = """
from modules.engine.engine import PythonEngine
from modules.screening.tiering import screen_query_all_lists
from modules.reporting.generator import generate_reports
from modules.common.records_store import populate_records_cache

populate_records_cache(force=False)
eng = PythonEngine()
hits = []
for q in ("Gazprom", "Sberbank"):
    res = screen_query_all_lists(q, client=eng, query_type="Organization", enable_transliteration=True)
    for src, sres in res.items():
        for h in sres.get("red_hits", []) + sres.get("orange_hits", []) + sres.get("info_hits", []):
            h.setdefault("source", src)
            hits.append(h)
            if len(hits) >= 25:
                break
        if len(hits) >= 25:
            break
    if len(hits) >= 25:
        break
assert len(hits) == 25, f"Expected 25 hits, got {len(hits)}"
generate_reports(
    search_type="Organization",
    inputs={"name": "Gazprom"},
    overall_banner="POTENTIAL_MATCH",
    source_statuses=[
        {"id": s, "authority": s, "date": "2026-12-01", "status": "OK", "tier": "POTENTIAL_MATCH", "below_count": 0}
        for s in res
    ],
    sanctions_hits=hits,
    include_full_records=True,
    skip_self_check=False,
)
"""

    workloads = {
        "slowest_20_queries": code_queries,
        "full_local_seed_index_refresh": code_refresh,
        "pdf_report_25_hits_full_records": code_pdf,
    }
    only = None
    if "--only" in sys.argv:
        idx_arg = sys.argv.index("--only")
        if idx_arg + 1 < len(sys.argv):
            only = sys.argv[idx_arg + 1]

    results = {}
    if only and OUT_PATH.is_file():
        results = json.loads(OUT_PATH.read_text(encoding="utf-8"))

    for name, code in workloads.items():
        if only and name != only:
            continue
        runs = []
        for idx in range(5):
            tmp = Path(tempfile.mkdtemp(prefix=f"t21_mem_{name}_{idx}_"))
            try:
                runs.append(_run_sampled(code, tmp))
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        results[name] = _stats(runs)
        print(name, results[name]["peak_mb_min"], results[name]["peak_mb_median"], results[name]["peak_mb_max"], flush=True)
        OUT_PATH.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
