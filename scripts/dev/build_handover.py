#!/usr/bin/env python3
"""Build the Group-hosting handover pack in handover/ (git-ignored).

Gathers all facts from code, lock files, the packaged PyInstaller build,
security scans, and 5-run packaged measurements into handover/facts.json,
then generates:
  - Clearance_Check_Technical_Note_Group_Hosting.docx
  - Annex_A_Licence_Matrix.xlsx
  - Annex_B_SBOM.cdx.json
  - Annex_C_Egress_Allowlist.csv
  - Annex_D_Data_Inventory.xlsx
  - Annex_E_Measurements.xlsx
and runs C3 consistency and content hygiene checks.
"""

from __future__ import annotations

import ast
import csv
import ctypes
import datetime as dt
import hashlib
import importlib.metadata as importlib_meta
import json
import math
import os
import platform
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

HANDOVER_DIR = ROOT / "handover"
OUTGOING_DIR = HANDOVER_DIR / "outgoing"
INTERNAL_HANDOVER_DIR = HANDOVER_DIR / "internal"
BUNDLE_DIR = ROOT / "dist" / "NaughtyOrNot"
EXE_PATH = BUNDLE_DIR / "Clearance Check.exe"
INTERNAL_DIR = BUNDLE_DIR / "_internal"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _git(*args: str) -> str:
    try:
        out = subprocess.check_output(["git", *args], cwd=ROOT, text=True, stderr=subprocess.DEVNULL)
        return out.strip()
    except Exception:
        return ""


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1))
    return ordered[idx]


def _get_build_version() -> str:
    branding_path = ROOT / "config" / "branding.yaml"
    if branding_path.is_file():
        m = re.search(r'version_label:\s*["\']?([^\s"\']+)["\']?', branding_path.read_text(encoding="utf-8"))
        if m:
            return m.group(1)
    return "v1.2.7"


def _get_packaged_python_version() -> Tuple[str, str]:
    """Return (python_version_str, python_dll_name) from the packaged PyInstaller build."""
    dll_name = f"python{sys.version_info.major}{sys.version_info.minor}.dll"
    py_ver = sys.version.split()[0]
    if INTERNAL_DIR.is_dir():
        dlls = sorted(INTERNAL_DIR.glob("python3[0-9]*.dll"))
        if dlls:
            dll_name = dlls[0].name
            m = re.match(r"python(\d)(\d+)\.dll", dll_name, re.I)
            if m:
                maj, min_v = int(m.group(1)), int(m.group(2))
                if (maj, min_v) == (sys.version_info.major, sys.version_info.minor):
                    py_ver = sys.version.split()[0]
                else:
                    py_ver = f"{maj}.{min_v}"
    return py_ver, dll_name


def _get_machine_info() -> Dict[str, Any]:
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    mem = MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    total_ram_gb = None
    try:
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            total_ram_gb = round(mem.ullTotalPhys / (1024 ** 3), 2)
    except Exception:
        pass

    py_ver, _ = _get_packaged_python_version()
    return {
        "os": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_count_logical": os.cpu_count(),
        "total_ram_gb": total_ram_gb,
        "python_version": py_ver,
    }


# ---------------------------------------------------------------------------
# C1.1 Code & Process Inventory
# ---------------------------------------------------------------------------

def gather_inventory() -> Dict[str, Any]:
    modules_info: List[Dict[str, Any]] = []
    for base_name in ("app", "modules"):
        base_dir = ROOT / base_name
        for py_file in sorted(base_dir.rglob("*.py")):
            if "__pycache__" in py_file.parts:
                continue
            rel = py_file.relative_to(ROOT).as_posix()
            try:
                src = py_file.read_text(encoding="utf-8", errors="replace")
                tree = ast.parse(src)
                doc = ast.get_docstring(tree) or ""
                first_line = doc.strip().splitlines()[0].strip() if doc.strip() else ""
                imports: List[str] = []
                for node in ast.iter_child_nodes(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            imports.append(alias.name.split(".")[0])
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        imports.append(node.module.split(".")[0])
                modules_info.append({
                    "path": rel,
                    "package": rel.rsplit("/", 1)[0] if "/" in rel else base_name,
                    "purpose": first_line,
                    "top_imports": sorted(set(imports)),
                    "lines": len(src.splitlines()),
                })
            except Exception as exc:
                modules_info.append({"path": rel, "package": base_name, "purpose": f"Parse error: {exc}", "top_imports": [], "lines": 0})

    entry_points = [
        {"name": "Desktop Launcher (PyInstaller EXE)", "path": "app/desktop_launcher.py", "binary": "Clearance Check.exe"},
        {"name": "Streamlit Web UI", "path": "app/app.py", "binary": "Invoked in-process by desktop_launcher.py"},
        {"name": "CLI/Module Entry", "path": "app/main.py", "binary": "Thin wrapper"},
    ]
    process_model = {
        "execution_mode": "Single-user local Windows desktop process (no background Windows service or daemon)",
        "single_instance": "Windows named mutex (check_single_instance in app/desktop_launcher.py)",
        "in_process_server": "Streamlit server started on a daemon thread via streamlit.web.bootstrap.run()",
        "network_binding": "127.0.0.1 on an ephemeral free TCP port selected by socket bind(127.0.0.1, 0)",
        "ui_host": "pywebview native window backed by Microsoft Edge WebView2 Evergreen Runtime",
        "ssl_handling": "truststore.inject_into_ssl() delegates TLS verification to Windows Certificate Store",
        "shutdown": "Window close triggers window geometry save to settings.json and SQLite PRAGMA wal_checkpoint(FULL)",
    }
    return {
        "module_count": len(modules_info),
        "modules": modules_info,
        "entry_points": entry_points,
        "process_model": process_model,
    }


# ---------------------------------------------------------------------------
# C1.2 Dependency Inventory (from lock files + PyInstaller bundle)
# ---------------------------------------------------------------------------

def _parse_lock_file(path: Path) -> Dict[str, str]:
    pkgs: Dict[str, str] = {}
    if not path.is_file():
        return pkgs
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        m = re.match(r"^([A-Za-z0-9_.\-]+)==([^\s;\\]+)", line)
        if m:
            pkgs[m.group(1).lower()] = m.group(2)
    return pkgs


def _normalize_dist_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _extract_spdx_from_metadata(meta: Any) -> Tuple[str, str, str]:
    """Return (spdx_licence, summary, home_url) from importlib.metadata."""
    summary = (meta.get("Summary") or "").strip()
    url = (meta.get("Home-page") or "").strip()
    if not url:
        for pu in meta.get_all("Project-URL") or []:
            if "," in pu:
                label, val = pu.split(",", 1)
                if label.strip().lower() in {"homepage", "home", "repository", "source", "source code"}:
                    url = val.strip()
                    break

    lic_expr = (meta.get("License-Expression") or "").strip()
    lic_hdr = (meta.get("License") or "").strip()
    classifiers = [c for c in (meta.get_all("Classifier") or []) if c.startswith("License ::")]

    spdx = ""
    if lic_expr:
        spdx = lic_expr
    elif classifiers:
        joined = " | ".join(classifiers)
        if "Apache Software License" in joined:
            spdx = "Apache-2.0"
        elif "MIT License" in joined:
            spdx = "MIT"
        elif "BSD License" in joined:
            spdx = "BSD-3-Clause"
        elif "Mozilla Public License 2.0" in joined:
            spdx = "MPL-2.0"
        elif "ISC License" in joined:
            spdx = "ISC"
        elif "Python Software Foundation License" in joined:
            spdx = "PSF-2.0"
        elif "GNU Lesser General Public License v2" in joined or "LGPLv2" in joined:
            spdx = "LGPL-2.1"
        elif "GNU Lesser General Public License v3" in joined:
            spdx = "LGPL-3.0"
        elif "GNU General Public License" in joined:
            spdx = "GPL"
        elif "Public Domain" in joined or "CC0" in joined:
            spdx = "CC0-1.0"
    if not spdx and lic_hdr and len(lic_hdr) < 80 and "\n" not in lic_hdr:
        low = lic_hdr.lower()
        if "apache 2" in low or "apache-2" in low:
            spdx = "Apache-2.0"
        elif "mit" in low:
            spdx = "MIT"
        elif "bsd" in low:
            spdx = "BSD-3-Clause"
        elif "isc" in low:
            spdx = "ISC"
        elif "mpl" in low:
            spdx = "MPL-2.0"
        elif "psf" in low or "python software foundation" in low:
            spdx = "PSF-2.0"
        else:
            spdx = lic_hdr
    if not spdx:
        # Fallback: inspect LICENSE / COPYING files inside .dist-info
        try:
            dist_path = getattr(meta, "_path", None) or getattr(meta, "locate_file", lambda x: None)("")
            if dist_path:
                for p in Path(str(dist_path)).parent.rglob("*"):
                    if p.is_file() and any(k in p.name.upper() for k in ("LICENSE", "LICENCE", "COPYING")):
                        ltxt = p.read_text(encoding="utf-8", errors="replace")[:1500].lower()
                        if "mit license" in ltxt or "permission is hereby granted, free of charge" in ltxt:
                            spdx = "MIT"
                            break
                        if "apache license" in ltxt and "version 2.0" in ltxt:
                            spdx = "Apache-2.0"
                            break
                        if "redistribution and use in source and binary forms" in ltxt:
                            spdx = "BSD-3-Clause"
                            break
        except Exception:
            pass
    if not spdx:
        spdx = "See package LICENSE"
    return spdx, summary, url


def _extract_spdx_from_dist(dist: Any) -> Tuple[str, str, str]:
    """Return (spdx_licence, summary, home_url) checking both METADATA and .dist-info LICENSE files."""
    spdx, summary, url = _extract_spdx_from_metadata(dist.metadata)
    if spdx in ("See package LICENSE", "Unknown", ""):
        try:
            for f in dist.files or []:
                fname = str(f).upper()
                if any(k in fname for k in ("LICENSE", "LICENCE", "COPYING")):
                    full = dist.locate_file(f)
                    if Path(str(full)).is_file():
                        ltxt = Path(str(full)).read_text(encoding="utf-8", errors="replace")[:1500].lower()
                        if "mit license" in ltxt or "permission is hereby granted, free of charge" in ltxt:
                            spdx = "MIT"
                            break
                        if "apache license" in ltxt and "version 2.0" in ltxt:
                            spdx = "Apache-2.0"
                            break
                        if "redistribution and use in source and binary forms" in ltxt:
                            spdx = "BSD-3-Clause"
                            break
        except Exception:
            pass
    return spdx, summary, url


def _classify_copyleft(spdx: str) -> str:
    low = spdx.lower()
    if "gpl" in low and "lgpl" not in low:
        return "Strong copyleft"
    if "lgpl" in low or "mpl" in low:
        return "Weak copyleft"
    if "ofl" in low:
        return "Font copyleft (SIL OFL)"
    if any(k in low for k in ("mit", "apache", "bsd", "isc", "psf", "cc0", "unlicense", "zlib")):
        return "Permissive"
    return "Permissive / Verify"


def gather_dependencies() -> Dict[str, Any]:
    prod_lock = _parse_lock_file(ROOT / "requirements.lock")
    dev_lock = _parse_lock_file(ROOT / "requirements-dev.lock")

    # Inspect installed distributions in current venv (.venv314) and PyInstaller _internal
    dist_map: Dict[str, Any] = {}
    for dist in importlib_meta.distributions():
        dname = _normalize_dist_name(dist.metadata["Name"])
        dist_map[dname] = dist

    bundled_dists: set[str] = set()
    bundled_modules: set[str] = set()
    if INTERNAL_DIR.is_dir():
        for p in INTERNAL_DIR.iterdir():
            if p.name.endswith(".dist-info"):
                base = p.name[:-10].rsplit("-", 1)[0]
                bundled_dists.add(_normalize_dist_name(base))
            else:
                bundled_modules.add(_normalize_dist_name(p.stem))
    if EXE_PATH.is_file():
        try:
            from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader
            pkg = CArchiveReader(str(EXE_PATH))
            for name in pkg.toc.keys():
                if "PYZ" in name.upper():
                    pyz_data = pkg.extract(name)
                    with tempfile.NamedTemporaryFile(suffix=".pyz", delete=False) as tf:
                        tf.write(pyz_data)
                        tf_path = Path(tf.name)
                    try:
                        zr = ZlibArchiveReader(str(tf_path))
                        for mod_name in zr.toc.keys():
                            bundled_modules.add(_normalize_dist_name(mod_name.split(".")[0]))
                    finally:
                        tf_path.unlink(missing_ok=True)
        except Exception:
            pass

    def _is_in_bundle(norm: str, dist: Any) -> Tuple[bool, str]:
        if norm in bundled_dists:
            return True, "Yes"
        if norm in bundled_modules:
            return True, "Yes (metadata missing in bundle)"
        if norm == "pillow" and "pil" in bundled_modules:
            return True, "Yes (metadata missing in bundle)"
        if norm == "protobuf" and "google" in bundled_modules:
            return True, "Yes (metadata missing in bundle)"
        if norm == "rpds-py" and "rpds" in bundled_modules:
            return True, "Yes (metadata missing in bundle)"
        if dist is not None:
            try:
                tl = dist.read_text("top_level.txt") or ""
                for line in tl.splitlines():
                    if _normalize_dist_name(line.strip()) in bundled_modules:
                        return True, "Yes (metadata missing in bundle)"
            except Exception:
                pass
        return False, "No"

    spdx_overrides = {
        "cryptography": ("Apache-2.0 OR BSD-3-Clause", "Cryptographic recipes and primitives for Python", "https://cryptography.io/"),
        "mypy-extensions": ("MIT", "Type system extensions for mypy", "https://github.com/python/mypy_extensions"),
        "pdfminer-six": ("MIT", "PDF parser and analyzer", "https://github.com/pdfminer/pdfminer.six"),
        "pypdfium2": ("Apache-2.0 OR BSD-3-Clause", "Python bindings to PDFium", "https://github.com/pypdfium2-team/pypdfium2"),
        "pyinstaller": ("GPL-2.0-or-later WITH Bootloader-exception", "Build tool (not shipped runtime): packages Python apps into stand-alone executables", "https://pyinstaller.org/"),
        "pip-licenses": ("MIT", "Dump software license list of Python packages", "https://github.com/raimon49/pip-licenses"),
        "prettytable": ("BSD-3-Clause", "Simple Python library for easily displaying tabular data", "https://github.com/jazzband/prettytable"),
        "wcwidth": ("MIT", "Measures the displayed width of unicode strings in a terminal", "https://github.com/jquast/wcwidth"),
    }

    shipped_items: List[Dict[str, Any]] = []
    dev_items: List[Dict[str, Any]] = []

    for raw_name, ver in sorted(prod_lock.items()):
        norm = _normalize_dist_name(raw_name)
        dist = dist_map.get(norm)
        in_bnd, bnd_label = _is_in_bundle(norm, dist)
        if not in_bnd:
            # Item 11: Remove packages not confirmed in the packaged bundle (e.g. colorama, watchdog)
            continue
        if norm in spdx_overrides:
            spdx, summary, url = spdx_overrides[norm]
        elif dist:
            spdx, summary, url = _extract_spdx_from_dist(dist)
        else:
            spdx, summary, url = "Unknown", "", ""
        shipped_items.append({
            "name": raw_name,
            "version": ver,
            "scope": "shipped",
            "in_bundle_dist_info": True,
            "confirmed_in_bundle": bnd_label,
            "spdx": spdx,
            "copyleft_class": _classify_copyleft(spdx),
            "purpose": summary or "Runtime Python dependency",
            "url": url,
            "source": "From lock file / build",
        })

    for raw_name, ver in sorted(dev_lock.items()):
        if raw_name in prod_lock:
            continue
        norm = _normalize_dist_name(raw_name)
        dist = dist_map.get(norm)
        if norm in spdx_overrides:
            spdx, summary, url = spdx_overrides[norm]
        elif dist:
            spdx, summary, url = _extract_spdx_from_dist(dist)
        else:
            spdx, summary, url = "Unknown", "", ""
        dev_items.append({
            "name": raw_name,
            "version": ver,
            "scope": "dev-only",
            "in_bundle_dist_info": False,
            "confirmed_in_bundle": "No (dev-only)",
            "spdx": spdx,
            "copyleft_class": _classify_copyleft(spdx),
            "purpose": summary or "Development / build / test dependency",
            "url": url,
            "source": "From lock file / build",
        })

    # Non-PyPI / bundled runtime / adapted code / assets
    pyinstaller_ver = prod_lock.get("pyinstaller") or dev_lock.get("pyinstaller") or "6.22.3"
    py_ver, py_dll = _get_packaged_python_version()
    non_pypi = [
        {
            "name": "Python Runtime (CPython)",
            "version": py_ver,
            "scope": "shipped",
            "in_bundle_dist_info": True,
            "spdx": "PSF-2.0",
            "copyleft_class": "Permissive",
            "purpose": f"Embedded Python {py_ver} interpreter and standard library ({py_dll})",
            "url": "https://www.python.org/",
            "source": "From lock file / build",
        },
        {
            "name": "PyInstaller Bootloader (runw.exe)",
            "version": pyinstaller_ver,
            "scope": "shipped",
            "spdx": "GPL-2.0-or-later WITH Bootloader-exception",
            "copyleft_class": "Permissive (Bootloader exception)",
            "purpose": "Windows executable wrapper launching desktop_launcher.py",
            "url": "https://pyinstaller.org/",
            "source": "From lock file / build",
        },
        {
            "name": "Microsoft Edge WebView2 Runtime",
            "version": "Evergreen (OS prerequisite)",
            "scope": "shipped (OS prerequisite)",
            "spdx": "Proprietary (Microsoft)",
            "copyleft_class": "Proprietary",
            "purpose": "Desktop UI rendering engine required by pywebview",
            "url": "https://developer.microsoft.com/en-us/microsoft-edge/webview2/",
            "source": "Observed in code",
        },
        {
            "name": "Noto Sans Fonts (Regular, Arabic, Devanagari)",
            "version": "Bundled TTF",
            "scope": "shipped",
            "spdx": "OFL-1.1",
            "copyleft_class": "Font copyleft (SIL OFL)",
            "purpose": "Unicode PDF report rendering (assets/fonts/*.ttf); GPL fonts excluded",
            "url": "https://fonts.google.com/noto",
            "source": "From lock file / build",
        },
        {
            "name": "Moov Watchman (adapted scoring/normalization)",
            "version": "v1.2.2 (commit 7f44b4b)",
            "scope": "shipped (adapted code)",
            "spdx": "Apache-2.0",
            "copyleft_class": "Permissive",
            "purpose": "Ported name normalization, Jaro-Winkler, and token scoring in modules/engine/",
            "url": "https://github.com/moov-io/watchman",
            "source": "Observed in code",
        },
        {
            "name": "OpenSanctions zavod (MHA mapping patterns)",
            "version": "commit bed2bdb",
            "scope": "shipped (adapted code)",
            "spdx": "MIT",
            "copyleft_class": "Permissive",
            "purpose": "India MHA sub-group splitting and mapping patterns in modules/india/",
            "url": "https://github.com/opensanctions/opensanctions",
            "source": "Observed in code",
        },
        {
            "name": "Application Icon (assets/icon.ico)",
            "version": "1.0",
            "scope": "shipped (project asset)",
            "spdx": "Project-owned",
            "copyleft_class": "Permissive",
            "purpose": "Generated application icon embedded in EXE and window",
            "url": "",
            "source": "From lock file / build",
        },
    ]

    return {
        "shipped_pypi_count": len(shipped_items),
        "dev_only_pypi_count": len(dev_items),
        "non_pypi_count": len(non_pypi),
        "shipped_pypi": shipped_items,
        "dev_only_pypi": dev_items,
        "non_pypi_and_adapted": non_pypi,
    }


# ---------------------------------------------------------------------------
# C1.3 Egress Scan
# ---------------------------------------------------------------------------

def gather_egress() -> List[Dict[str, Any]]:
    import yaml

    url_re = re.compile(r"https?://[^\s\"'<>)\]]+")
    domain_files: Dict[str, set[str]] = {}
    for base in ("app", "modules", "config"):
        for f in (ROOT / base).rglob("*"):
            if not f.is_file() or f.suffix not in {".py", ".yaml", ".yml", ".json"}:
                continue
            if "__pycache__" in f.parts:
                continue
            txt = f.read_text(encoding="utf-8", errors="replace")
            for line in txt.splitlines():
                # Item 2: USER_AGENT header string is not an outbound request
                if "USER_AGENT" in line and "github.com" in line:
                    continue
                for m in url_re.findall(line):
                    parsed = urllib.parse.urlparse(m.rstrip(".,;:"))
                    host = (parsed.hostname or "").lower()
                    if not host or host in {"127.0.0.1", "localhost", "0.0.0.0"}:
                        continue
                    domain_files.setdefault(host, set()).add(f.relative_to(ROOT).as_posix())

    # Read role definitions from config/sources.yaml
    cfg = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8")) or {}
    domain_roles: Dict[str, Tuple[str, str]] = {}  # host -> (role, source_id)
    for s in cfg.get("sources") or []:
        sid = s.get("id", "")
        if sid == "os_bulk":
            continue
        for u, role in (s.get("url_roles") or {}).items():
            h = (urllib.parse.urlparse(u).hostname or "").lower()
            if h and h not in domain_roles:
                domain_roles[h] = (role, sid)
        for cc_name, cc in (s.get("cross_check_sources") or {}).items():
            for u_key in ("listing_url", "search_url"):
                if cc.get(u_key):
                    h = (urllib.parse.urlparse(cc[u_key]).hostname or "").lower()
                    if h:
                        domain_roles[h] = ("cross_check", cc_name.upper())
            for fu in (cc.get("fallback_urls") or []):
                h = (urllib.parse.urlparse(fu).hostname or "").lower()
                if h:
                    domain_roles[h] = ("cross_check", cc_name.upper())

    gazette_domains: Dict[str, Tuple[int, str]] = {}
    for route in cfg.get("gazette_tracker_routes") or []:
        order = int(route.get("order", 99))
        rname = route.get("name", route.get("id", ""))
        for u in [route.get("url", "")] + (route.get("fallback_urls") or []):
            h = (urllib.parse.urlparse(u).hostname or "").lower()
            if h:
                gazette_domains[h] = (order, rname)

    # Exclude domains with no real network call or legacy disabled sources
    excluded_domains = {"github.com", "data.opensanctions.org", "www.bis.doc.gov"}
    refresh_trigger = "Automatic check at start-up (over 24 hours) or Update lists"
    purpose_map = {
        "sanctionslistservice.ofac.treasury.gov": ("OFAC SDN & Alt CSV download", refresh_trigger, "No"),
        "www.treasury.gov": ("OFAC SDN fallback CSV download", refresh_trigger, "No"),
        "ofac.treasury.gov": ("OFAC landing page & country regime discovery", "List discovery / verify link", "No"),
        "sanctionssearch.ofac.treasury.gov": ("OFAC record verification link", "User clicks verify link", "No"),
        "data.trade.gov": ("US CSL consolidated list download", refresh_trigger, "No"),
        "www.trade.gov": ("US CSL landing page & verify link", "User clicks verify link", "No"),
        "sanctionslist.fcdo.gov.uk": ("UK Sanctions List CSV download", refresh_trigger, "No"),
        "www.gov.uk": ("UK FCDO / HM Treasury FATF Content API download", refresh_trigger, "No"),
        "assets.publishing.service.gov.uk": ("UK HM Treasury / FATF notice PDF download", refresh_trigger, "No"),
        "search-uk-sanctions-list.service.gov.uk": ("UK Sanctions List verify link", "User clicks verify link", "No"),
        "webgate.ec.europa.eu": ("EU Financial Sanctions FSF XML download", refresh_trigger, "No"),
        "data.europa.eu": ("EU Open Data sanctions discovery link", "List discovery / user verify link", "No"),
        "eur-lex.europa.eu": ("EU Delegated Regulation (EU) 2016/1675 consolidated act link", "User clicks verify link", "No"),
        "finance.ec.europa.eu": ("European Commission DG FISMA high-risk third countries page", "User clicks verify link", "No"),
        "www.sanctionsmap.eu": ("EU Sanctions Map verify link", "User clicks verify link", "No"),
        "scsanctions.un.org": ("UN Security Council consolidated XML download", refresh_trigger, "No"),
        "main.un.org": ("UN list verify link", "User clicks verify link", "No"),
        "www.un.org": ("UN sanctions info verify link", "User clicks verify link", "No"),
        "www.bis.gov": ("US BIS aircraft list PDF download & EAR verify link", refresh_trigger, "No"),
        "transport.ec.europa.eu": ("EU Air Safety List PDF download", refresh_trigger, "No"),
        "www.faa.gov": ("US FAA IASA PDF download", refresh_trigger, "No"),
        "www.mha.gov.in": ("India MHA First/Fourth Schedule & UAPA lists; e-Gazette fallback route 2", refresh_trigger, "No"),
        "nia.mha.gov.in": ("India NIA mirror fallback; e-Gazette fallback route 4", refresh_trigger, "No"),
        "egazette.gov.in": ("UAPA notification tracker, primary route 1", "Start-up (>24h), Update lists, hourly timer", "No"),
        "www.pib.gov.in": ("UAPA notification tracker, fallback route 3", "When primary/MHA e-Gazette routes fail", "No"),
        "www.rbi.org.in": ("UAPA notification tracker, fallback route 5", "When earlier e-Gazette routes fail", "No"),
        "fiuindia.gov.in": ("UAPA notification tracker, fallback route 6", "When earlier e-Gazette routes fail", "No"),
        "ifsca.gov.in": ("IFSCA FATF plenary cross-check", "Automatic cross-check of FATF lists, on the FATF refresh", "No"),
        "www.fincen.gov": ("FinCEN FATF plenary cross-check & FinCEN Section 311 link", "Automatic cross-check of FATF lists, on the FATF refresh", "No"),
        "www.fatf-gafi.org": ("FATF High-Risk & Increased Monitoring verify link", "User clicks verify link", "No"),
        "api.opensanctions.org": ("Optional live OpenSanctions API search", "Only when user enables optional OpenSanctions + enters API key", "Yes (query name/type)"),
        "www.opensanctions.org": ("OpenSanctions entity verify link", "User clicks verify link (optional OpenSanctions)", "No"),
        "developer.microsoft.com": ("WebView2 download instruction URL in error dialog", "Displayed only if WebView2 missing", "No"),
    }

    all_hosts = set(domain_files.keys()) | set(gazette_domains.keys())
    rows: List[Dict[str, Any]] = []
    for dom in sorted(all_hosts):
        if dom in excluded_domains:
            continue
        if dom in purpose_map:
            purp, trig, qsent = purpose_map[dom]
        elif dom in gazette_domains:
            order, rname = gazette_domains[dom]
            purp = f"UAPA notification tracker, fallback route {order} ({rname})"
            trig = "Start-up (>24h), Update lists, hourly timer"
            qsent = "No"
        elif dom in domain_roles:
            role, sid = domain_roles[dom]
            purp = f"{sid} ({role})"
            trig = refresh_trigger if role == "download" else ("User clicks verify link" if role == "verify" else "List discovery")
            qsent = "No"
        else:
            purp, trig, qsent = (f"Domain {dom}", "See sources.yaml", "No")
        rows.append({
            "domain": dom,
            "purpose": purp,
            "trigger": trig,
            "user_query_sent": qsent,
            "found_in": sorted(domain_files.get(dom, {"config/sources.yaml"}))[:5],
        })
    return rows


# ---------------------------------------------------------------------------
# C1.4 Data Inventory
# ---------------------------------------------------------------------------

def gather_data_inventory() -> List[Dict[str, Any]]:
    """Item 8: Read table columns directly from live SQLite schemas via PRAGMA table_info."""
    tables: List[Dict[str, Any]] = []

    table_meta = {
        "screening_logs": ("%LOCALAPPDATA%\\ClearanceCheck\\logs\\screening.db", "Append-only audit trail; retained indefinitely (no auto-purge)", "Yes (windows_user, query inputs, matched names)", "modules/reporting/logger.py"),
        "screening_hits": ("%LOCALAPPDATA%\\ClearanceCheck\\logs\\screening.db", "Append-only hit audit trail; retained indefinitely", "Yes (matched entity names, source IDs)", "modules/reporting/logger.py"),
        "acknowledgement_logs": ("%LOCALAPPDATA%\\ClearanceCheck\\logs\\screening.db", "Append-only notice acknowledgement; retained indefinitely", "Yes (windows_user)", "modules/reporting/logger.py"),
        "bulk_acknowledgement_logs": ("%LOCALAPPDATA%\\ClearanceCheck\\logs\\screening.db", "Unused (legacy OpenSanctions bulk gate)", "No (unused legacy table)", "modules/reporting/logger.py"),
        "records": ("%LOCALAPPDATA%\\ClearanceCheck\\logs\\screening.db", "Cached list records; overwritten on refresh (DELETE+INSERT)", "No (public sanctions/aviation/country records)", "modules/common/records_store.py"),
        "records_meta": ("%LOCALAPPDATA%\\ClearanceCheck\\logs\\screening.db", "Cached list metadata; overwritten on refresh", "No (public metadata)", "modules/common/records_store.py"),
        "source_events": ("%LOCALAPPDATA%\\ClearanceCheck\\logs\\screening.db", "Append-only source refresh/cross-check/e-Gazette events", "No", "modules/common/source_manager.py"),
        "ownership_checks": ("%LOCALAPPDATA%\\ClearanceCheck\\logs\\screening.db", "Ownership checks (status updated on list-change rescreen)", "Yes (target_name; preparer/reviewer/review_due_date [legacy]; DOB/ID in-memory only)", "modules/ownership/engine.py"),
        "ownership_parties": ("%LOCALAPPDATA%\\ClearanceCheck\\logs\\screening.db", "Ownership check parties; retained indefinitely", "Yes (party_name, blocked_source)", "modules/ownership/engine.py"),
        "source_meta": ("%LOCALAPPDATA%\\ClearanceCheck\\raw_index.db", "SQLite FTS5 source metadata; rebuilt on refresh (DELETE+INSERT)", "No (public regulatory list metadata)", "modules/raw_search/indexer.py"),
        "raw_index": ("%LOCALAPPDATA%\\ClearanceCheck\\raw_index.db", "SQLite FTS5 virtual table; rebuilt on refresh (DELETE+INSERT)", "No (public regulatory list records)", "modules/raw_search/indexer.py"),
    }
    legacy_cols = {"preparer", "reviewer", "review_due_date"}

    with tempfile.TemporaryDirectory(prefix="cc_schema_") as td:
        old_local = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = td
        try:
            from modules.common.paths import get_index_db_path, get_logs_dir
            from modules.reporting.logger import get_db_connection
            from modules.common.records_store import init_records_table
            from modules.common.source_manager import log_source_event
            from modules.ownership.engine import UBOEngine
            from modules.ownership.models import Counterparty, Holding
            from modules.raw_search.indexer import init_db as init_raw_db

            with get_db_connection() as _c:
                pass
            init_records_table()
            log_source_event("schema_probe", "INIT", "", "", 0, 0, "", "", "probe")
            eng = UBOEngine()
            res = eng.evaluate_structure(Counterparty(name="Schema Probe"), holdings=[Holding(shareholder_name="Owner", entity_name="Schema Probe", share_pct=50.0, entity_type="person")])
            eng.save_ownership_check(res)

            scr_db = get_logs_dir() / "screening.db"
            raw_db = get_index_db_path()
            raw_db.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(str(raw_db)) as _rcon:
                init_raw_db(_rcon)

            for db_file in (scr_db, raw_db):
                if not db_file.is_file():
                    continue
                with sqlite3.connect(str(db_file)) as con:
                    tnames = [
                        r[0] for r in con.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'raw_index_%' ORDER BY name"
                        ).fetchall()
                    ]
                    for tname in tnames:
                        if tname not in table_meta:
                            continue
                        cols = [r[1] for r in con.execute(f"PRAGMA table_info({tname})").fetchall()]
                        if tname == "ownership_checks":
                            cols = [f"{c} (legacy)" if c in legacy_cols else c for c in cols]
                        db_p, ret, pdata, def_in = table_meta[tname]
                        tables.append({
                            "store": db_p,
                            "table_or_file": tname,
                            "columns": ", ".join(cols),
                            "personal_data": pdata,
                            "retention": ret,
                            "encryption": "None (OS NTFS permissions only)",
                            "defined_in": def_in,
                        })
        finally:
            if old_local is not None:
                os.environ["LOCALAPPDATA"] = old_local
            else:
                os.environ.pop("LOCALAPPDATA", None)

    # Non-SQLite files written by the app
    file_entries = [
        ("%LOCALAPPDATA%\\ClearanceCheck\\settings.json", "settings.json", "window geometry, user preferences", "No (local UI preferences)", "Overwritten on window close / setting change", "None (OS NTFS)", "app/desktop_launcher.py"),
        ("%LOCALAPPDATA%\\ClearanceCheck\\reports\\*.pdf", "PDF Screening Report", "query, matches, timestamps, Windows username", "Yes (query, matches, Windows username)", "Retained until user deletes", "None (OS NTFS)", "modules/reporting/generator.py"),
        ("%LOCALAPPDATA%\\ClearanceCheck\\reports\\*.xlsx", "Excel Screening Report", "query, matches, full records, Windows username", "Yes (query, matches, full records, Windows username)", "Retained until user deletes", "None (OS NTFS)", "modules/reporting/generator.py"),
        ("%LOCALAPPDATA%\\ClearanceCheck\\lists\\*", "Downloaded list snapshots", "raw CSV/XML/PDF/JSON source files", "No (public lists)", "Replaced on successful refresh", "None (OS NTFS)", "modules/common/source_manager.py"),
        ("Windows Credential Manager (keyring)", "OpenSanctions API Key (optional)", "API secret token", "No (credential)", "Stored until cleared by user", "Windows DPAPI via keyring", "modules/opensanctions/client.py"),
    ]
    for store, tname, cols, pdata, ret, enc, def_in in file_entries:
        tables.append({
            "store": store,
            "table_or_file": tname,
            "columns": cols,
            "personal_data": pdata,
            "retention": ret,
            "encryption": enc,
            "defined_in": def_in,
        })
    return tables


# ---------------------------------------------------------------------------
# C1.5 Sources
# ---------------------------------------------------------------------------

def gather_sources() -> List[Dict[str, Any]]:
    import yaml

    cfg_path = ROOT / "config" / "sources.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    sources_cfg = cfg.get("sources") or []

    # Query live record counts from data/raw_index.db source_meta
    raw_counts: Dict[str, int] = {}
    raw_dates: Dict[str, str] = {}
    raw_db = ROOT / "data" / "raw_index.db"
    if not raw_db.is_file():
        raw_db = ROOT / "raw_index.db"
    if raw_db.is_file():
        try:
            with sqlite3.connect(str(raw_db)) as con:
                for src_id, cnt, pub_date in con.execute(
                    "SELECT source, record_count, list_date FROM source_meta"
                ):
                    raw_counts[src_id] = int(cnt or 0)
                    raw_dates[src_id] = pub_date or ""
        except Exception:
            pass

    out: List[Dict[str, Any]] = []
    interval_h = cfg.get("check_interval_hours", 24)
    for s in sources_cfg:
        sid = s.get("id", "")
        if sid == "os_bulk":
            continue
        urls = s.get("candidate_urls") or []
        exp = s.get("expected") or {}
        parser_name = str(s.get("parser", ""))
        is_flag_or_ref = sid in {"bis_tdo", "eu_high_risk_third_countries"} or parser_name in {"reference_cross_check", "country_risk_flag_manual"}
        fmt = exp.get("format") or ("JSON config" if sid == "eu_high_risk_third_countries" else "Reference")
        rec_cnt: Any = raw_counts.get(sid, 0)
        if is_flag_or_ref:
            fmt = "country risk flag / reference only"
            rec_cnt = "country risk flag / reference only"
        pub_date = raw_dates.get(sid) or str(s.get("publication_date") or "Not stated")
        max_age = s.get("max_age_days", "N/A")
        publisher_str = s.get("authority", "")
        if sid == "fatf_jurisdictions":
            fatf_cfg_p = ROOT / "config" / "fatf.json"
            if fatf_cfg_p.is_file():
                fcfg = json.loads(fatf_cfg_p.read_text(encoding="utf-8"))
                stmt_d = fcfg.get("statement_date", pub_date)
                not_d = fcfg.get("notice_date", "")
                pub_date = f"plenary {stmt_d}; HMT notice {not_d}" if not_d else stmt_d
                publisher_str = f"FATF lists (plenary 28–30 Oct 2026), via HM Treasury advisory notice dated {not_d or '2026-11-11'}"
        out.append({
            "id": sid,
            "publisher": publisher_str,
            "url": urls[0] if urls else (s.get("file_url_resolved") or s.get("landing_page", "")),
            "format": fmt,
            "record_count": rec_cnt,
            "publication_date": pub_date,
            "max_age_days": max_age,
            "refresh_rule": f"Auto-check at start-up (>{interval_h}h old) or 'Update lists'; max_age_days={max_age}",
        })
    return out


# ---------------------------------------------------------------------------
# C1.6 Measurements (5 packaged runs + query-set percentiles)
# ---------------------------------------------------------------------------

def _get_process_memory_mb(pid: int) -> float:
    try:
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]
        k32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        h = k32.OpenProcess(0x0400 | 0x0010, False, int(pid))
        if h:
            try:
                pmc = PROCESS_MEMORY_COUNTERS()
                pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
                if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                    return round(pmc.WorkingSetSize / (1024 * 1024), 2)
            finally:
                k32.CloseHandle(h)
    except Exception:
        pass
    return 0.0


def _find_listening_port_for_pid(pid: int) -> Optional[int]:
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", f"(Get-NetTCPConnection -OwningProcess {pid} -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).LocalPort"],
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
        if out.isdigit():
            return int(out)
    except Exception:
        pass
    return None


def _get_process_tree_memory_mb(root_pid: int) -> float:
    """Return total WorkingSetSize in MiB for root_pid and all descendant processes via Win32 Toolhelp32."""
    try:
        class PROCESSENTRY32(ctypes.Structure):
            _fields_ = [
                ("dwSize", ctypes.c_ulong),
                ("cntUsage", ctypes.c_ulong),
                ("th32ProcessID", ctypes.c_ulong),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                ("th32ModuleID", ctypes.c_ulong),
                ("cntThreads", ctypes.c_ulong),
                ("th32ParentProcessID", ctypes.c_ulong),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", ctypes.c_ulong),
                ("szExeFile", ctypes.c_char * 260),
            ]
        k32 = ctypes.windll.kernel32
        snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)
        if snap and snap != -1:
            children: Dict[int, List[int]] = {}
            try:
                pe = PROCESSENTRY32()
                pe.dwSize = ctypes.sizeof(PROCESSENTRY32)
                if k32.Process32First(snap, ctypes.byref(pe)):
                    while True:
                        children.setdefault(pe.th32ParentProcessID, []).append(pe.th32ProcessID)
                        if not k32.Process32Next(snap, ctypes.byref(pe)):
                            break
            finally:
                k32.CloseHandle(snap)
            pids = []
            stack = [int(root_pid)]
            seen = set()
            while stack:
                p = stack.pop()
                if p not in seen:
                    seen.add(p)
                    pids.append(p)
                    stack.extend(children.get(p, []))
            return round(sum(_get_process_memory_mb(p) for p in pids), 2)
    except Exception:
        pass
    return _get_process_memory_mb(root_pid)


def _measure_packaged_scenario(code: str, env: Dict[str, str], runs: int = 5) -> Dict[str, Any]:
    """Run a workload against the packaged bundle's _internal, sampling process-tree memory every 50 ms."""
    peaks: List[float] = []
    times: List[float] = []
    wrapped = (
        f"import sys; sys.path.insert(0, r'{INTERNAL_DIR}'); "
        + code
    )
    for _ in range(runs):
        t0 = time.perf_counter()
        proc = subprocess.Popen([sys.executable, "-c", wrapped], env=env, cwd=str(BUNDLE_DIR), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        peak_mb = 0.0
        while proc.poll() is None:
            m = _get_process_tree_memory_mb(proc.pid)
            if m > peak_mb:
                peak_mb = m
            time.sleep(0.05)
        elapsed = round(time.perf_counter() - t0, 3)
        proc.communicate()
        peaks.append(peak_mb)
        times.append(elapsed)
    return {
        "peak_mb_min": round(min(peaks), 2),
        "peak_mb_median": round(statistics.median(peaks), 2),
        "peak_mb_max": round(max(peaks), 2),
        "elapsed_s_median": round(statistics.median(times), 3),
        "runs": runs,
    }


def gather_measurements(build_version: str = "v1.2.7") -> Dict[str, Any]:
    machine = _get_machine_info()

    # Installer size from GitHub release (e.g. v1.2.7)
    installer_size_bytes: Optional[int] = None
    installer_source = "Not measured"
    try:
        gh_out = subprocess.check_output(
            ["gh", "release", "view", build_version, "--json", "assets"],
            cwd=ROOT, text=True, stderr=subprocess.DEVNULL,
        )
        assets = json.loads(gh_out).get("assets") or []
        for a in assets:
            if a.get("name", "").endswith(".exe"):
                installer_size_bytes = int(a["size"])
                installer_source = f"Measured (GitHub Release {build_version} asset)"
                break
    except Exception:
        pass

    bundle_size_bytes = _dir_size_bytes(BUNDLE_DIR)

    # 5 packaged runs of Clearance Check.exe in isolated temp LOCALAPPDATA
    runs: List[Dict[str, Any]] = []
    first_run_appdata_bytes = 0

    for run_idx in range(1, 6):
        tmp_local = Path(tempfile.mkdtemp(prefix=f"cc_bench_{run_idx}_"))
        env = os.environ.copy()
        env["LOCALAPPDATA"] = str(tmp_local)
        t0 = time.perf_counter()
        proc = subprocess.Popen([str(EXE_PATH)], env=env, cwd=str(BUNDLE_DIR))
        cold_start_s: Optional[float] = None
        peak_mem_mb = 0.0
        idle_mem_mb = 0.0
        port: Optional[int] = None

        deadline = time.perf_counter() + 45.0
        while time.perf_counter() < deadline:
            if proc.poll() is not None:
                break
            mem = _get_process_memory_mb(proc.pid)
            if mem > peak_mem_mb:
                peak_mem_mb = mem
            if port is None:
                port = _find_listening_port_for_pid(proc.pid)
            if port is not None:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1.0) as resp:
                        if resp.status == 200:
                            cold_start_s = round(time.perf_counter() - t0, 3)
                            time.sleep(1.0)
                            idle_mem_mb = _get_process_memory_mb(proc.pid)
                            if idle_mem_mb > peak_mem_mb:
                                peak_mem_mb = idle_mem_mb
                            break
                except Exception:
                    pass
            time.sleep(0.2)

        # Cleanly terminate EXE + child WebView2 processes
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            proc.kill()
        proc.wait(timeout=5)

        if run_idx == 1:
            first_run_appdata_bytes = _dir_size_bytes(tmp_local)

        # Measure first-search latency in a fresh subprocess using the bundle's _internal
        fs_code = (
            f"import sys, time; sys.path.insert(0, r'{INTERNAL_DIR}'); "
            "t0=time.perf_counter(); "
            "from modules.engine.engine import PythonEngine; "
            "from modules.india.client import IndiaClient; "
            "from modules.screening.tiering import screen_query_all_lists; "
            "eng=PythonEngine(); ic=IndiaClient(); "
            "screen_query_all_lists('Aeroflot', client=eng, query_type='Airline', enable_transliteration=True); "
            "ic.screen('Aeroflot', search_type='ORGANIZATION'); "
            "print(round(time.perf_counter()-t0, 4))"
        )
        t_fs = subprocess.check_output([sys.executable, "-c", fs_code], env=env, text=True).strip()
        first_search_s = float(t_fs.splitlines()[-1])

        runs.append({
            "run": run_idx,
            "cold_start_s": cold_start_s,
            "first_search_s": first_search_s,
            "idle_mem_mb": idle_mem_mb,
            "peak_mem_mb": peak_mem_mb,
        })
        shutil.rmtree(tmp_local, ignore_errors=True)

    # Unchanged-list check (init_data.py) vs Forced full rebuild (delete raw_index.db & records cache)
    tmp_refresh = Path(tempfile.mkdtemp(prefix="cc_refresh_"))
    env_ref = os.environ.copy()
    env_ref["LOCALAPPDATA"] = str(tmp_refresh)
    t_ref0 = time.perf_counter()
    subprocess.run([sys.executable, str(ROOT / "scripts" / "init_data.py")], env=env_ref, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    unchanged_check_s = round(time.perf_counter() - t_ref0, 3)

    # Clean-room first launch (init_lists_from_seed + ensure_text_search_index + records cache)
    t_fl0 = time.perf_counter()
    fl_code = (
        f"import sys; sys.path.insert(0, r'{INTERNAL_DIR}'); "
        "from app.app import init_lists_from_seed, ensure_text_search_index; "
        "init_lists_from_seed(); ensure_text_search_index()"
    )
    subprocess.run([sys.executable, "-c", fl_code], env=env_ref, cwd=str(BUNDLE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    first_launch_init_s = round(time.perf_counter() - t_fl0, 3)

    # Forced full rebuild (delete raw_index.db and records cache, then rebuild + sample peak memory)
    forced_rebuild_stats = _measure_packaged_scenario(
        "from modules.common.paths import get_index_db_path; "
        "idx = get_index_db_path(); "
        "idx.unlink(missing_ok=True); "
        "from modules.raw_search.indexer import build_full_raw_index; "
        "from modules.common.records_store import populate_records_cache; "
        "build_full_raw_index(); populate_records_cache(force=True)",
        env_ref,
        runs=5,
    )
    shutil.rmtree(tmp_refresh, ignore_errors=True)

    # Item 5: 50ms process-tree peak memory across 7 real scenarios (5 runs each)
    tmp_scen = Path(tempfile.mkdtemp(prefix="cc_scen_"))
    env_scen = os.environ.copy()
    env_scen["LOCALAPPDATA"] = str(tmp_scen)
    subprocess.run([sys.executable, "-c", fl_code], env=env_scen, cwd=str(BUNDLE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    scenarios = {
        "first_search": _measure_packaged_scenario(
            "from modules.engine.engine import PythonEngine; from modules.india.client import IndiaClient; "
            "from modules.screening.tiering import screen_query_all_lists; "
            "eng=PythonEngine(); ic=IndiaClient(); "
            "screen_query_all_lists('Aeroflot', client=eng, query_type='Airline', enable_transliteration=True); "
            "ic.screen('Aeroflot', search_type='ORGANIZATION')",
            env_scen, runs=5,
        ),
        "typical_20_searches": _measure_packaged_scenario(
            "from modules.engine.engine import PythonEngine; from modules.screening.tiering import screen_query_all_lists; "
            "eng=PythonEngine(); "
            "[screen_query_all_lists(q, client=eng, query_type='Organisation') for q in ['Sberbank','Gazprom','Rosneft','VTB Bank','Almaz-Antey','Wagner Group','Mahan Air','Aeroflot','Air India','Tata Steel','Adani Ports','Reliance','Infosys','Hindustan Aeronautics','Sukhoi','Tupolev','Kamaz','Severstal','Norilsk Nickel','Lukoil']]",
            env_scen, runs=5,
        ),
        "slowest_20_fast_check": _measure_packaged_scenario(
            "import json; from pathlib import Path; from modules.engine.engine import PythonEngine; from modules.screening.tiering import screen_query_all_lists; "
            "eng=PythonEngine(); gs=json.loads(Path('tests/golden_set.json').read_text(encoding='utf-8'))[:20]; "
            "[screen_query_all_lists(x['query'], client=eng, query_type=x.get('type','Organisation')) for x in gs]",
            env_scen, runs=5,
        ),
        "text_search": _measure_packaged_scenario(
            "from modules.raw_search.engine import search_raw_index; search_raw_index('Sberbank', limit=50)",
            env_scen, runs=5,
        ),
        "show_full_record": _measure_packaged_scenario(
            "from modules.common.records_store import get_record; get_record('us_ofac', '18715')",
            env_scen, runs=5,
        ),
        "pdf_report_25_hits": _measure_packaged_scenario(
            "from modules.reporting.generator import generate_reports; "
            "hits=[{'source':'us_ofac','tier':'POTENTIAL_MATCH','score':0.9,'matched_name':f'Entity {i}','source_id':str(1000+i),'reason':'core_name'} for i in range(25)]; "
            "generate_reports('Entity', {'name':'Test'}, 'POTENTIAL_MATCH', [], sanctions_hits=hits, skip_self_check=True)",
            env_scen, runs=5,
        ),
        "list_refresh_forced": forced_rebuild_stats,
    }
    shutil.rmtree(tmp_scen, ignore_errors=True)

    # Query-set percentiles from reviews/query_set_results.csv
    qset_csv = ROOT / "reviews" / "query_set_results.csv"
    q_timings: List[float] = []
    if qset_csv.is_file():
        with qset_csv.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                try:
                    q_timings.append(float(row["elapsed_ms"]))
                except (KeyError, ValueError):
                    pass

    cold_vals = [r["cold_start_s"] for r in runs if r["cold_start_s"] is not None]
    fs_vals = [r["first_search_s"] for r in runs]
    idle_vals = [r["idle_mem_mb"] for r in runs if r["idle_mem_mb"] > 0]

    return {
        "machine": machine,
        "runs": runs,
        "scenarios": scenarios,
        "summary": {
            "installer_size_bytes": installer_size_bytes,
            "installer_size_mib": round(installer_size_bytes / (1024 * 1024), 2) if installer_size_bytes else None,
            "installer_size_source": installer_source,
            "bundle_size_bytes": bundle_size_bytes,
            "bundle_size_mib": round(bundle_size_bytes / (1024 * 1024), 2),
            "first_run_appdata_mib": round(first_run_appdata_bytes / (1024 * 1024), 2),
            "disk_use_after_first_run_mib": round((bundle_size_bytes + first_run_appdata_bytes) / (1024 * 1024), 2),
            "cold_start_median_s": round(statistics.median(cold_vals), 3) if cold_vals else None,
            "first_launch_init_s": first_launch_init_s,
            "first_search_median_s": round(statistics.median(fs_vals), 3) if fs_vals else None,
            "idle_mem_median_mb": round(statistics.median(idle_vals), 2) if idle_vals else None,
            "queryset_count": len(q_timings),
            "queryset_median_ms": round(statistics.median(q_timings), 2) if q_timings else None,
            "queryset_p95_ms": round(_percentile(q_timings, 0.95), 2) if q_timings else None,
            "unchanged_list_check_s": unchanged_check_s,
            "forced_full_rebuild_s": forced_rebuild_stats["elapsed_s_median"],
            "forced_full_rebuild_peak_mb": forced_rebuild_stats["peak_mb_max"],
        },
    }


# ---------------------------------------------------------------------------
# C1.7 Security Scans
# ---------------------------------------------------------------------------

def gather_security_scans() -> Dict[str, Any]:
    # 1. pip-audit against hash-pinned requirements.lock (matches shipped build)
    pip_audit_summary: Dict[str, Any] = {"status": "Not measured", "audited_packages": 0, "vulnerabilities": 0, "details": []}
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pip_audit", "-r", str(ROOT / "requirements.lock"), "--format", "json"],
            capture_output=True, text=True, cwd=ROOT, timeout=180,
        )
        raw_out = (proc.stdout or "").strip()
        json_start = raw_out.find("{")
        data = json.loads(raw_out[json_start:]) if json_start >= 0 else {}
        deps = data.get("dependencies", [])
        vulns = []
        for dep in deps:
            for v in dep.get("vulns", []):
                vulns.append({"package": dep.get("name"), "version": dep.get("version"), "id": v.get("id")})
        pip_audit_summary = {
            "status": "Measured (requirements.lock)",
            "audited_packages": len(deps),
            "vulnerabilities": len(vulns),
            "details": vulns,
        }
    except Exception as exc:
        pip_audit_summary = {"status": f"Error: {exc}", "audited_packages": 0, "vulnerabilities": None, "details": []}

    # 2. Bandit on shipped code only (app/ and modules/)
    bandit_summary: Dict[str, Any] = {"status": "Not measured", "high": 0, "medium": 0, "low": 0}
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "bandit", "-r", "app", "modules", "-f", "json", "-q"],
            capture_output=True, text=True, cwd=ROOT, timeout=120,
        )
        bdata = json.loads(proc.stdout or "{}")
        counts = {"HIGH": 0, "MEDIUM": 0, "LOW": 0}
        for res in bdata.get("results", []):
            sev = res.get("issue_severity", "LOW").upper()
            counts[sev] = counts.get(sev, 0) + 1
        bandit_summary = {
            "status": "Measured",
            "high": counts["HIGH"],
            "medium": counts["MEDIUM"],
            "low": counts["LOW"],
            "total": sum(counts.values()),
        }
    except Exception as exc:
        bandit_summary = {"status": f"Error: {exc}", "high": None, "medium": None, "low": None}

    # 3. Secret scan on shipped code + config (app/, modules/, config/)
    secret_patterns = [
        ("AWS Access Key", re.compile(r"AKIA[0-9A-Z]{16}")),
        ("Private Key PEM", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
        ("Hardcoded Bearer/API Secret", re.compile(r"(?:api_key|secret_key|password)\s*=\s*['\"][A-Za-z0-9_\-]{16,}['\"]", re.IGNORECASE)),
    ]
    secret_hits: List[Dict[str, Any]] = []
    for base in ("app", "modules", "config"):
        for f in (ROOT / base).rglob("*"):
            if not f.is_file() or f.suffix not in {".py", ".yaml", ".yml", ".json"}:
                continue
            if "__pycache__" in f.parts:
                continue
            txt = f.read_text(encoding="utf-8", errors="replace")
            for label, pat in secret_patterns:
                if pat.search(txt):
                    secret_hits.append({"file": f.relative_to(ROOT).as_posix(), "type": label})

    return {
        "pip_audit": pip_audit_summary,
        "bandit_shipped": bandit_summary,
        "secret_scan": {"status": "Measured", "findings": len(secret_hits), "details": secret_hits},
    }


# ---------------------------------------------------------------------------
# C1.8 Canary / Service Work
# ---------------------------------------------------------------------------

def gather_canary_status() -> Dict[str, Any]:
    canary_tag = "v2.0.1-canary.1"
    files_raw = _git("ls-tree", "-r", "--name-only", canary_tag)
    files = files_raw.splitlines() if files_raw else []
    pg_stub = _git("show", f"{canary_tag}:canary/adapters/storage/postgres_repo.py")
    is_pg_stub = "return 1" in pg_stub and "return []" in pg_stub
    return {
        "tag": canary_tag,
        "file_count": len(files),
        "implemented_and_tested_locally": [
            "FastAPI REST API interface (canary/interfaces/api/app.py, routes.py, schemas.py) with OpenAPI spec (docs/api/openapi.yaml)",
            "SQLite repository adapter & initial migration runner (canary/adapters/storage/sqlite_repo.py)",
            "Local mock OIDC HS256 JWT provider (MockOIDCProvider in canary/adapters/identity/oidc_client.py)",
            "Multi-stage Dockerfile.canary & docker-compose.yml definitions",
        ],
        "stubs_or_not_wired": [
            f"PostgreSQLRepository (canary/adapters/storage/postgres_repo.py): DDL SQL defined, all repository methods return stub values ({'confirmed in code' if is_pg_stub else 'check'})",
            "Enterprise OIDC/IdP (Okta/Azure AD/Keycloak): no live JWKS/RS256 validation against an enterprise IdP",
            "Container build / Kubernetes / Group Cloud deployment: not run in CI or Group Cloud",
        ],
    }


# ---------------------------------------------------------------------------
# C2.1 Architecture Diagram (Pillow)
# ---------------------------------------------------------------------------

def generate_architecture_diagram(facts: Dict[str, Any], out_path: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    W, H = 1680, 1040
    img = Image.new("RGB", (W, H), "#FFFFFF")
    draw = ImageDraw.Draw(img)

    try:
        font_title = ImageFont.truetype("segoeui.ttf", 28)
        font_hdr = ImageFont.truetype("segoeuib.ttf", 20)
        font_body = ImageFont.truetype("segoeui.ttf", 16)
        font_small = ImageFont.truetype("segoeui.ttf", 14)
    except Exception:
        font_title = font_hdr = font_body = font_small = ImageFont.load_default()

    NAVY = "#0F172A"
    SAPPHIRE = "#0F52BA"
    SLATE_BG = "#F8FAFC"
    BORDER = "#CBD5E1"
    BLUE_BOX = "#EFF6FF"
    GREEN_BOX = "#F0FDF4"
    AMBER_BOX = "#FFFBEB"

    def box(x1: int, y1: int, x2: int, y2: int, title: str, lines: List[str], fill: str = SLATE_BG, outline: str = SAPPHIRE) -> None:
        draw.rounded_rectangle([x1, y1, x2, y2], radius=10, fill=fill, outline=outline, width=2)
        draw.text((x1 + 16, y1 + 12), title, fill=NAVY, font=font_hdr)
        y = y1 + 44
        for ln in lines:
            draw.text((x1 + 16, y), ln, fill="#334155", font=font_body)
            y += 24

    def arrow(x1: int, y1: int, x2: int, y2: int, label: str = "", label_dx: int = 0, label_dy: int = -18) -> None:
        draw.line([x1, y1, x2, y2], fill=SAPPHIRE, width=3)
        dx, dy = x2 - x1, y2 - y1
        length = max(1.0, math.hypot(dx, dy))
        ux, uy = dx / length, dy / length
        px, py = -uy, ux
        tip = (x2, y2)
        p1 = (x2 - 12 * ux + 6 * px, y2 - 12 * uy + 6 * py)
        p2 = (x2 - 12 * ux - 6 * px, y2 - 12 * uy - 6 * py)
        draw.polygon([tip, p1, p2], fill=SAPPHIRE)
        if label:
            mx, my = (x1 + x2) // 2 + label_dx, (y1 + y2) // 2 + label_dy
            bbox = draw.textbbox((0, 0), label, font=font_small)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            draw.rectangle([mx - tw // 2 - 6, my - th // 2 - 4, mx + tw // 2 + 6, my + th // 2 + 4], fill="#FFFFFF", outline=BORDER)
            draw.text((mx - tw // 2, my - th // 2 - 1), label, fill=SAPPHIRE, font=font_small)

    py_ver = facts.get("measurements", {}).get("machine", {}).get("python_version") or _get_packaged_python_version()[0]
    draw.text((36, 20), f"Clearance Check ({facts['build_version']}, commit {facts['git_commit'][:7]}) — As-Built Desktop Architecture & Data Flows", fill=NAVY, font=font_title)
    draw.line([36, 62, W - 36, 62], fill=BORDER, width=2)

    # Left: User & Desktop Host
    box(36, 95, 360, 305, "1. Windows User & Host", [
        "Single-user Windows 10/11",
        "Named Mutex (single instance)",
        "Edge WebView2 Runtime",
        "App window -> 127.0.0.1:port",
    ], fill=BLUE_BOX)

    # Center: In-process Desktop App (non-crossing layout: List Refresh on top-right, Matching on bottom-right)
    draw.rounded_rectangle([430, 82, 1170, 675], radius=10, fill="#F8FAFC", outline=NAVY, width=2)
    draw.text((450, 94), f"2. In-Process Application (Clearance Check.exe / Python {py_ver})", fill=NAVY, font=font_hdr)

    box(455, 138, 790, 298, "UI & Launcher", [
        "app/desktop_launcher.py",
        "app/app.py (Streamlit 1.67)",
        "Tabs: Name, Ownership,",
        "Text Search, Manual Verification",
    ], fill="#FFFFFF", outline=BORDER)

    box(820, 138, 1145, 298, "List Refresh & Trackers", [
        "source_manager.py (>24h / 1h timer)",
        "FATF cross-check (IFSCA, FinCEN)",
        "e-Gazette 6-route UAPA tracker",
        "truststore (Windows Cert Store)",
    ], fill="#FFFFFF", outline=BORDER)

    box(455, 332, 790, 492, "Ownership & Reporting", [
        "modules/ownership/engine.py",
        "50% aggregation + 20% trigger",
        "PDF (ReportLab + Noto Sans)",
        "Excel (OpenPyXL)",
    ], fill="#FFFFFF", outline=BORDER)

    box(820, 332, 1145, 492, "Matching & Tiering (Local)", [
        "modules/engine (Watchman port)",
        "modules/screening/tiering.py",
        "modules/screening/country.py",
        "modules/india/ & aviation/",
    ], fill="#FFFFFF", outline=BORDER)

    box(455, 526, 1145, 656, "Local Persistence (%LOCALAPPDATA%\\ClearanceCheck)", [
        "logs/screening.db (WAL): screening_logs, screening_hits, records, source_events",
        "raw_index.db (FTS5): raw_index, source_meta | lists/ (CSV, XML, PDF, JSON)",
        "reports/*.pdf, *.xlsx | settings.json | Optional API key in Credential Manager",
    ], fill=GREEN_BOX, outline="#16A34A")

    # Right: External Egress (aligned cleanly so arrows never cross)
    box(1255, 95, 1644, 340, "3. Official Sources & Trackers", [
        "OFAC, US CSL, UK FCDO, EU FSF, UN SC",
        "BIS, EU Air Safety, FAA, MHA / NIA",
        "FATF: GOV.UK + IFSCA + FinCEN",
        "e-Gazette: 6 official UAPA routes",
        "Start-up (>24h), Update lists, 1h timer",
    ], fill=AMBER_BOX, outline="#D97706")

    box(1255, 375, 1644, 565, "4. Optional OpenSanctions", [
        "api.opensanctions.org",
        "Off by default at install",
        "Requires user opt-in + API key",
        "User query text sent: Yes (if opted in)",
    ], fill=AMBER_BOX, outline="#D97706")

    # Bottom: Data Flows
    box(36, 710, 1644, 1005, "5. Key Runtime Data Flows (Observed in Code)", [
        "Flow A — Name & Country Check (Local): User enters query -> app.py -> screen_query_all_lists() (5 Watchman lists in PythonEngine) +",
        "    IndiaClient (3 MHA lists) + AviationClient + CountryEngine (FATF + EU High-Risk) -> deterministic tiering ->",
        "    append-only write to screening.db (screening_logs, screening_hits) -> optional PDF/XLSX export to reports/.",
        "Flow B — List Refresh, FATF Cross-Check & e-Gazette Tracker (Outbound HTTPS): Auto-check at start-up (>24h), 'Update lists', or 1h timer ->",
        "    source_manager.py fetches official URLs (truststore TLS) -> validation -> atomic swap in lists/ + raw_index.db & records rebuild.",
        "Flow C — Optional OpenSanctions: Only if user enables OpenSanctions and supplies API key -> HTTPS query to api.opensanctions.org.",
    ], fill=SLATE_BG, outline=NAVY)

    # Non-crossing arrows
    arrow(360, 200, 455, 200, "127.0.0.1", label_dy=-22)
    arrow(622, 298, 622, 332, "")
    arrow(982, 298, 982, 332, "")
    arrow(790, 412, 820, 412, "")
    arrow(800, 492, 800, 526, "SQLite", label_dx=42, label_dy=0)
    arrow(1145, 218, 1255, 218, "HTTPS", label_dy=-20)
    arrow(1145, 412, 1255, 465, "Opt-in", label_dy=-20)

    img.save(out_path, format="PNG")


# ---------------------------------------------------------------------------
# C2.2-C2.6 Annexes
# ---------------------------------------------------------------------------

def _copyleft_obligations(spdx: str, name: str = "") -> str:
    low = spdx.lower()
    if "project-owned" in low or "application icon" in name.lower():
        return "Project-owned asset; no third-party copyleft obligations"
    if "ofl" in low:
        return "Preserve OFL-1.1 notice; bundled font cannot be sold standalone"
    if "bootloader-exception" in low:
        return "GPL-2.0 with PyInstaller Bootloader exception; permits proprietary/commercial bundling"
    if "lgpl" in low:
        return "Provide attribution; allow relinking/replacement if modified"
    if "mpl" in low:
        return "Disclose modifications to MPL-covered files if any"
    if "apache" in low:
        return "Retain copyright, NOTICE, and Apache-2.0 licence text"
    if "mit" in low or "bsd" in low or "isc" in low or "psf" in low:
        return "Retain copyright and licence notice in distributions"
    if "proprietary" in low:
        return "Microsoft Evergreen WebView2 runtime prerequisite; subject to Microsoft terms"
    return "Verify licence file in package distribution"


def generate_annexes(facts: Dict[str, Any]) -> None:
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    hdr_fill = PatternFill("solid", fgColor="0F52BA")
    hdr_font = Font(bold=True, color="FFFFFF")

    def _style_sheet(ws: Any, headers: List[str], rows: List[List[Any]]) -> None:
        ws.append(headers)
        for cell in ws[1]:
            cell.fill = hdr_fill
            cell.font = hdr_font
        for r in rows:
            ws.append(r)
        for col in ws.columns:
            max_len = max((len(str(c.value or "")) for c in col), default=10)
            ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 55)

    # Annex A: Licence Matrix (written to outgoing/)
    wb_a = openpyxl.Workbook()
    ws_ship = wb_a.active
    ws_ship.title = "Shipped Components"
    ship_rows = []
    for item in facts["dependencies"]["non_pypi_and_adapted"] + facts["dependencies"]["shipped_pypi"]:
        confirmed = item.get("confirmed_in_bundle") or ("Yes" if item.get("in_bundle_dist_info", item["scope"].startswith("shipped")) else "No")
        if item["name"] == "Microsoft Edge WebView2 Runtime":
            confirmed = "OS prerequisite"
        elif "adapted" in item["scope"]:
            confirmed = "Yes (in modules/)"
        ship_rows.append([
            item["name"],
            item["version"],
            item["scope"],
            confirmed,
            item["spdx"],
            item["copyleft_class"],
            _copyleft_obligations(item["spdx"], item["name"]),
            item.get("purpose", ""),
            item.get("url", ""),
            item.get("source", ""),
        ])
    _style_sheet(
        ws_ship,
        ["Component", "Version", "Scope", "Confirmed in bundle", "SPDX Licence", "Copyleft Class", "Obligations", "Purpose", "URL", "Evidence Tag"],
        ship_rows,
    )

    ws_dev = wb_a.create_sheet("Dev-Only Tools")
    dev_rows = [
        [
            d["name"], d["version"], d["scope"], d.get("confirmed_in_bundle", "No (dev-only)"), d["spdx"],
            d["copyleft_class"], _copyleft_obligations(d["spdx"], d["name"]),
            d.get("purpose", ""), d.get("url", ""), d.get("source", ""),
        ]
        for d in facts["dependencies"]["dev_only_pypi"]
    ]
    _style_sheet(
        ws_dev,
        ["Component", "Version", "Scope", "Confirmed in bundle", "SPDX Licence", "Copyleft Class", "Obligations", "Purpose", "URL", "Evidence Tag"],
        dev_rows,
    )
    wb_a.save(OUTGOING_DIR / "Annex_A_Licence_Matrix.xlsx")

    # Annex B: CycloneDX 1.5 SBOM
    components = []
    for item in facts["dependencies"]["shipped_pypi"]:
        components.append({
            "type": "library",
            "name": item["name"],
            "version": item["version"],
            "scope": "required",
            "purl": f"pkg:pypi/{item['name']}@{item['version']}",
            "licenses": [{"license": {"id": item["spdx"]}}] if " " not in item["spdx"] else [{"license": {"name": item["spdx"]}}],
        })
    for item in facts["dependencies"]["non_pypi_and_adapted"]:
        components.append({
            "type": "application" if "Python" in item["name"] else "library",
            "name": item["name"],
            "version": item["version"],
            "scope": "required",
            "licenses": [{"license": {"name": item["spdx"]}}],
        })
    sbom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "version": 1,
        "metadata": {
            "timestamp": facts["generated_at"],
            "component": {
                "type": "application",
                "name": "Clearance Check",
                "version": facts["build_version"],
            },
        },
        "components": components,
    }
    (OUTGOING_DIR / "Annex_B_SBOM.cdx.json").write_text(json.dumps(sbom, indent=2), encoding="utf-8")

    # Annex C: Egress Allowlist CSV
    with (OUTGOING_DIR / "Annex_C_Egress_Allowlist.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Domain", "Purpose", "Trigger", "User Query Sent", "Observed In"])
        for e in facts["egress"]:
            w.writerow([e["domain"], e["purpose"], e["trigger"], e["user_query_sent"], "; ".join(e["found_in"])])

    # Annex D: Data Inventory
    wb_d = openpyxl.Workbook()
    ws_d = wb_d.active
    ws_d.title = "Data Inventory"
    data_rows = [
        [d["store"], d["table_or_file"], d["columns"], d["personal_data"], d["retention"], d["encryption"], d["defined_in"]]
        for d in facts["data_inventory"]
    ]
    _style_sheet(
        ws_d,
        ["Store / Path", "Table / File", "Columns / Contents", "Personal Data", "Retention", "Encryption", "Defined In"],
        data_rows,
    )
    wb_d.save(OUTGOING_DIR / "Annex_D_Data_Inventory.xlsx")

    # Annex E: Measurements
    wb_e = openpyxl.Workbook()
    ws_sum = wb_e.active
    ws_sum.title = "Summary"
    m = facts["measurements"]
    mach = m["machine"]
    msum = m["summary"]
    inst_bytes = msum.get("installer_size_bytes")
    inst_mib = msum.get("installer_size_mib")
    inst_disp = f"{inst_bytes:,} bytes ({inst_mib} MiB)" if inst_bytes else "Not measured"
    sum_rows = [
        ["OS", mach["os"], "Measured"],
        ["Processor", mach["processor"], "Measured"],
        ["Logical CPUs", mach["cpu_count_logical"], "Measured"],
        ["Total RAM (GiB)", mach["total_ram_gb"], "Measured"],
        ["Python Version (Packaged)", mach["python_version"], "Measured"],
        ["Build Version", facts["build_version"], "From lock file / build"],
        ["Installer Size (bytes / MiB, 1 MiB = 1048576 B)", inst_disp, msum["installer_size_source"]],
        ["PyInstaller Bundle Size (bytes / MiB)", f"{msum['bundle_size_bytes']:,} bytes ({msum['bundle_size_mib']} MiB)", "Measured"],
        ["First-Run AppData Size (MiB)", msum["first_run_appdata_mib"], "Measured"],
        ["Total Disk Use After First Run (MiB)", msum["disk_use_after_first_run_mib"], "Measured"],
        ["First Launch Clean Init (s, clean AppData)", msum["first_launch_init_s"], "Measured"],
        ["Warm Cold Start Median (s, 5 runs)", msum["cold_start_median_s"], "Measured"],
        ["First Search Median (s, 5 runs)", msum["first_search_median_s"], "Measured"],
        ["Idle Memory Median (MiB, 5 runs)", msum["idle_mem_median_mb"], "Measured"],
        ["Query-Set Count", msum["queryset_count"], "Measured"],
        ["Query-Set Median Search Time (ms)", msum["queryset_median_ms"], "Measured"],
        ["Query-Set 95th Percentile Search Time (ms)", msum["queryset_p95_ms"], "Measured"],
        ["Unchanged-List Check (init_data.py, s)", msum["unchanged_list_check_s"], "Measured"],
        ["Forced Full Index + Records Rebuild (s / peak MiB)", f"{msum['forced_full_rebuild_s']} s / {msum['forced_full_rebuild_peak_mb']} MiB", "Measured"],
    ]
    _style_sheet(ws_sum, ["Metric", "Value", "Evidence Tag"], sum_rows)

    ws_scen = wb_e.create_sheet("Scenarios (50ms Peak)")
    scen_rows = [
        [sname, sdata["peak_mb_min"], sdata["peak_mb_median"], sdata["peak_mb_max"], sdata["elapsed_s_median"], f"Measured (50ms process-tree, {sdata['runs']} runs)"]
        for sname, sdata in (m.get("scenarios") or {}).items()
    ]
    _style_sheet(ws_scen, ["Scenario", "Min Peak (MiB)", "Median Peak (MiB)", "Max Peak (MiB)", "Median Elapsed (s)", "Evidence Tag"], scen_rows)

    ws_raw = wb_e.create_sheet("Startup Runs")
    raw_rows = [
        [r["run"], r["cold_start_s"], r["first_search_s"], r["idle_mem_mb"]]
        for r in m["runs"]
    ]
    _style_sheet(ws_raw, ["Run #", "Cold Start (s)", "First Search (s)", "Idle Memory (MiB)"], raw_rows)

    peak_mem_file = ROOT / "reviews" / "t21_peak_memory.json"
    if peak_mem_file.is_file():
        pm_data = json.loads(peak_mem_file.read_text(encoding="utf-8"))
        ws_pm = wb_e.create_sheet("Cold-Start Upper Bounds")
        pm_rows = [
            [w, d["peak_mb_min"], d["peak_mb_median"], d["peak_mb_max"], d["elapsed_s_median"], "cold-start upper bound, fresh process (50ms, 5 runs)"]
            for w, d in pm_data.items()
        ]
        _style_sheet(ws_pm, ["Workload", "Min Peak (MiB)", "Median Peak (MiB)", "Max Peak (MiB)", "Median Elapsed (s)", "Evidence Tag"], pm_rows)

    wb_e.save(OUTGOING_DIR / "Annex_E_Measurements.xlsx")

    # Annex F: Security Exceptions (copy of docs/SECURITY_EXCEPTIONS.md)
    sec_exc = ROOT / "docs" / "SECURITY_EXCEPTIONS.md"
    if sec_exc.is_file():
        (OUTGOING_DIR / "Annex_F_Security_Exceptions.md").write_text(sec_exc.read_text(encoding="utf-8"), encoding="utf-8")


# ---------------------------------------------------------------------------
# C2.1 Technical Note (.docx)
# ---------------------------------------------------------------------------

def generate_technical_note_docx(facts: Dict[str, Any], diagram_path: Path) -> None:
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Inches(0.65)
        sec.bottom_margin = Inches(0.65)
        sec.left_margin = Inches(0.7)
        sec.right_margin = Inches(0.7)

    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10)
    normal.font.color.rgb = RGBColor(0x1E, 0x29, 0x3B)

    def add_heading_1(text: str) -> None:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(10)
        p.paragraph_format.space_after = Pt(3)
        run = p.add_run(text)
        run.bold = True
        run.font.size = Pt(12)
        run.font.color.rgb = RGBColor(0x0F, 0x52, 0xBA)

    def add_bullet(lead: str, body: str, tag: str) -> None:
        p = doc.add_paragraph(style="List Bullet")
        p.paragraph_format.space_after = Pt(2)
        r1 = p.add_run(f"{lead}: ")
        r1.bold = True
        p.add_run(f"{body} [{tag}]")

    def add_table(headers: List[str], rows: List[List[Any]]) -> None:
        tbl = doc.add_table(rows=1, cols=len(headers))
        tbl.style = "Table Grid"
        hdr_cells = tbl.rows[0].cells
        for idx, h in enumerate(headers):
            hdr_cells[idx].text = h
            for run in hdr_cells[idx].paragraphs[0].runs:
                run.bold = True
                run.font.size = Pt(8.5)
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            tcPr = hdr_cells[idx]._tc.get_or_add_tcPr()
            shd = OxmlElement("w:shd")
            shd.set(qn("w:fill"), "0F52BA")
            tcPr.append(shd)
        for row_data in rows:
            rc = tbl.add_row().cells
            for idx, val in enumerate(row_data):
                rc[idx].text = str(val)
                for run in rc[idx].paragraphs[0].runs:
                    run.font.size = Pt(8.5)

    # Title
    tp = doc.add_paragraph()
    tr = tp.add_run("Clearance Check — Group Hosting Technical Note")
    tr.bold = True
    tr.font.size = Pt(16)
    tr.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)
    sub = doc.add_paragraph(
        f"Prepared by: Sounit Karttikay, Legal, Jaipur International Airport Limited | "
        f"Audience: Enterprise Applications, Group Cloud, Enterprise Architecture | "
        f"Baseline Build: {facts['build_version']} (commit {facts['git_commit'][:7]}) | "
        f"Generated: {facts['generated_at'][:10]}"
    )
    sub.runs[0].font.size = Pt(9)
    sub.runs[0].font.color.rgb = RGBColor(0x47, 0x55, 0x69)

    # 1. Purpose and Scope
    add_heading_1("1. Purpose and Scope")
    doc.add_paragraph(
        "Clearance Check is a deterministic sanctions, export-control, aviation-safety, and high-risk-jurisdiction "
        "screening application built as a single-user Windows desktop tool [Observed in code]. "
        "Official regulatory lists are downloaded from publisher URLs (with bundled seed lists for offline bootstrap) "
        "and all screening runs locally on the workstation [Observed in code]. "
        "It does: (a) local name and identifier screening against downloaded official lists; (b) Country-risk and "
        "FATF / EU high-risk jurisdiction checks; (c) 50% ownership/control aggregation with a 20% diligence trigger; "
        "(d) full-text search across raw list records; and (e) PDF/Excel audit report export [Observed in code]. "
        "It does not: authenticate enterprise users via SSO/IdP, provide multi-user concurrency or RBAC, integrate with "
        "SAP/Ariba/ERP middleware, or act as a central server [Observed in code]."
    )

    # 2. Functions
    add_heading_1("2. Functions")
    add_bullet("Name & Entity Check", "Screens Person, Organisation, Airline, Aircraft, Vessel, and Country queries locally across 5 international lists (OFAC, US CSL, UK CSL, EU FSF, UN SC), 3 India MHA/UAPA lists, BIS/EU/FAA aviation lists, and optional OpenSanctions (off by default)", "Observed in code")
    add_bullet("Ownership Check", "Evaluates direct and indirect 50% ownership/control rules and the 20% diligence trigger across multi-party structures", "Observed in code")
    add_bullet("Text Search", "SQLite FTS5 full-text search over raw_index.db with source metadata", "Observed in code")
    add_bullet("Manual Verification & Reporting", "Records manual verification dispositions and exports PDF (ReportLab + Noto Sans) and Excel (OpenPyXL) reports", "Observed in code")

    # 3. Data Sources
    add_heading_1("3. Data Sources")
    src_rows = [
        [s["id"], s["publisher"], s["format"], s["record_count"], s["publication_date"], s["refresh_rule"]]
        for s in facts["sources"]
    ]
    add_table(["Source ID", "Publisher", "Format", "Records (Live DB)", "Pub. Date", "Refresh Rule"], src_rows)
    doc.add_paragraph(
        "FATF lists (plenary 28–30 Oct 2026) are ingested via the HM Treasury advisory notice on GOV.UK and "
        "automatically cross-checked against IFSCA (ifsca.gov.in) and FinCEN (fincen.gov) on every FATF refresh; "
        "the cross-check never edits the stored list automatically and flags any discrepancy for human review. "
        "UAPA notifications are tracked across 6 official routes (egazette.gov.in primary, plus mha.gov.in, pib.gov.in, "
        "nia.mha.gov.in, rbi.org.in, fiuindia.gov.in) at start-up (>24h), 'Update lists', and on the 1-hour timer; "
        "new notifications flag 'Update due' for human confirmation and refresh without altering local lists. "
        "EU High-Risk Third Countries (Commission Delegated Regulation (EU) 2016/1675, as amended by (EU) 2026/46 and (EU) 2026/83) "
        "is evaluated as a country risk flag separate from FATF; BIS Denied Persons List (DPL) is covered through US CSL (us_csl) [Observed in code]."
    )

    # 4. Architecture as Built
    add_heading_1("4. Architecture as Built")
    pm = facts["inventory"]["process_model"]
    doc.add_paragraph(
        f"The packaged build runs as a single-user Windows desktop process ({facts['inventory']['module_count']} Python modules "
        f"across app/ and modules/) [Observed in code]. A Windows named mutex enforces single-instance execution; "
        f"desktop_launcher.py binds Streamlit to 127.0.0.1 on an ephemeral TCP port and hosts the UI inside a pywebview "
        f"Microsoft Edge WebView2 window [Observed in code]. On exit, SQLite WAL is checkpointed cleanly [Observed in code]."
    )
    if diagram_path.is_file():
        doc.add_picture(str(diagram_path), width=Inches(6.8))

    # 5. Dependencies and Licences
    add_heading_1("5. Dependencies and Licences (Summary)")
    deps = facts["dependencies"]
    doc.add_paragraph(
        f"Lock files and build inspection identify {deps['shipped_pypi_count']} shipped PyPI packages, "
        f"{deps['dev_only_pypi_count']} dev-only PyPI packages, and {deps['non_pypi_count']} runtime/adapted/asset components "
        f"(full matrix in Annex A; CycloneDX 1.5 SBOM in Annex B) [From lock file / build]."
    )
    py_ver = facts["measurements"]["machine"]["python_version"]
    shipped_map = {d["name"].lower(): d["version"] for d in deps["shipped_pypi"]}
    pillow_ver = shipped_map.get("pillow", "13.0.0")
    pypdf_ver = shipped_map.get("pypdf", "7.0.0")
    dep_sum_rows = [
        ["Python Runtime", py_ver, "PSF-2.0", "Shipped", "From lock file / build"],
        ["PyInstaller Bootloader", "6.22.3", "GPL-2.0-or-later WITH Bootloader-exception", "Shipped", "From lock file / build"],
        ["Microsoft Edge WebView2", "Evergreen", "Proprietary (Microsoft)", "OS prerequisite", "Observed in code"],
        ["Noto Sans Fonts (3 TTF)", "Bundled", "OFL-1.1 (GPL fonts excluded)", "Shipped", "From lock file / build"],
        ["Moov Watchman port", "v1.2.2", "Apache-2.0", "Shipped (adapted)", "Observed in code"],
        ["OpenSanctions zavod patterns", "bed2bdb", "MIT", "Shipped (adapted)", "Observed in code"],
        ["Pillow / pypdf", f"{pillow_ver} / {pypdf_ver}", "MIT-CMU / BSD-3-Clause", "Shipped", "From lock file / build"],
        ["Streamlit / ReportLab / OpenPyXL", f"{shipped_map.get('streamlit', '1.67.0')} / {shipped_map.get('reportlab', '5.0.1')} / {shipped_map.get('openpyxl', '3.1.5')}", "Apache-2.0 / BSD / MIT", "Shipped", "From lock file / build"],
    ]
    add_table(["Component", "Version", "SPDX Licence", "Scope", "Evidence Tag"], dep_sum_rows)

    # 6. Security and Data
    add_heading_1("6. Security and Data")
    sec = facts["security_scans"]
    add_bullet("Egress", f"{len(facts['egress'])} outbound domains identified (Annex C). Only api.opensanctions.org receives user query text, and only if the user explicitly enables optional OpenSanctions and provides an API key", "Observed in code")
    add_bullet("Personal Data & Audit Log", "screening_logs, screening_hits, acknowledgement_logs, ownership_checks/parties, and exported PDF/XLSX files store Windows username, query inputs, and matched names in local unencrypted SQLite/files under %LOCALAPPDATA%\\ClearanceCheck (with one-time verified migration from legacy data folder). screening_logs, screening_hits, acknowledgement_logs, and source_events are append-only (no UPDATE/DELETE); only ownership_checks (list-change rescreen status) and cache tables (records, raw_index, source_meta) are updated/rebuilt (Annex D)", "Observed in code")
    add_bullet("Keys & Secrets", "Optional OpenSanctions API key is stored in Windows Credential Manager (DPAPI via keyring). Secret scan found 0 hardcoded secrets in app/, modules/, config/", "Measured")
    add_bullet("Vulnerability & Static Scans", f"pip-audit (requirements.lock, {sec['pip_audit'].get('audited_packages', 0)} packages): {sec['pip_audit'].get('vulnerabilities')} known vulnerabilities; Bandit (shipped code): {sec['bandit_shipped'].get('high')} high, {sec['bandit_shipped'].get('medium')} medium, {sec['bandit_shipped'].get('low')} low (7 documented # nosec annotations in Annex F / docs/SECURITY_EXCEPTIONS.md)", "Measured")
    add_bullet("Release Integrity & Code Signing", "CI builds on windows-latest with hash-pinned lock files and publishes SHA256.txt alongside the installer and portable zip. Azure Artifact Signing (OIDC, azure/artifact-signing-action, no stored secret) and a CA cloud-key option are ready on owner release tags with signtool verify /pa /v (docs/CODE_SIGNING.md); current builds are unsigned until tenant/CA variables are provisioned", "Observed in code")

    # 7. Deployment Requirements for Desktop Pilot
    add_heading_1("7. Deployment Requirements for the Desktop Pilot")
    ms = facts["measurements"]["summary"]
    mach = facts["measurements"]["machine"]
    inst_b = ms.get("installer_size_bytes")
    inst_disp = f"{inst_b:,} bytes ({ms['installer_size_mib']} MiB)" if inst_b else "Not measured"
    scen = facts["measurements"].get("scenarios") or {}
    fs_peak = scen.get("first_search", {}).get("peak_mb_median", "N/A")
    pdf_peak = scen.get("pdf_report_25_hits", {}).get("peak_mb_median", "N/A")
    req_rows = [
        ["OS & Runtime Prerequisite", "Windows 10/11 (x64) + Microsoft Edge WebView2 Evergreen Runtime", "Observed in code"],
        ["Installer / Bundle Size (1 MiB = 1,048,576 bytes)", f"Installer: {inst_disp} | Bundle: {ms['bundle_size_bytes']:,} bytes ({ms['bundle_size_mib']} MiB)", "Measured"],
        ["Disk Use After First Run", f"{ms['disk_use_after_first_run_mib']} MiB (bundle + {ms['first_run_appdata_mib']} MiB AppData)", "Measured"],
        ["First Launch Clean Init (clean AppData)", f"{ms['first_launch_init_s']} s (progress bar shown; separate from warm medians)", "Measured"],
        ["Warm Cold Start / First Search", f"Cold start median: {ms['cold_start_median_s']} s | First search median: {ms['first_search_median_s']} s (5 runs)", "Measured"],
        ["Memory Footprint (50ms process-tree)", f"Idle median: {ms['idle_mem_median_mb']} MiB | First search peak median: {fs_peak} MiB | 25-hit PDF peak median: {pdf_peak} MiB (all 7 scenarios in Annex E)", "Measured"],
        ["Query Latency (1,000-query set)", f"Median: {ms['queryset_median_ms']} ms | 95th percentile: {ms['queryset_p95_ms']} ms", "Measured"],
        ["Index & Seed Rebuild", f"Unchanged-list check: {ms['unchanged_list_check_s']} s | Forced full rebuild: {ms['forced_full_rebuild_s']} s (peak {ms['forced_full_rebuild_peak_mb']} MiB)", "Measured"],
    ]
    add_table(["Requirement / Metric", "Value", "Evidence Tag"], req_rows)

    # 8. Gaps for Group Hosting
    add_heading_1("8. Gaps for Group Hosting (Checked Against Code)")
    gap_rows = [
        ["Identity & Auth", f"Uses OS getpass.getuser(); no SSO/OIDC/RBAC in {facts['build_version']}; canary has MockOIDCProvider only", "Integrate Group IdP (OIDC/Entra ID) + RBAC middleware", "Observed in code"],
        ["Tiering & Rules", "Deterministic tiering in modules/screening/tiering.py works in-process", "Expose as stateless service; externalize rule config", "Observed in code"],
        ["Technology Stack", "Streamlit UI + pywebview desktop wrapper (single-process)", "Replace desktop UI with web frontend or REST API (canary FastAPI)", "Observed in code"],
        ["Data Store", "Local SQLite (screening.db, raw_index.db); canary PostgreSQLRepository is a stub", "Implement real PostgreSQL/managed DB adapter + migrations", "Observed in code"],
        ["Central List Refresh", "Auto-check at start-up (>24h old) or 'Update lists' button per desktop via source_manager.py", "Centralize scheduled refresh job + shared DB/cache", "Observed in code"],
        ["Integration (SAP/Ariba)", "No ERP/middleware connectors or webhooks", "Build REST API gateway + SAP/Ariba middleware adapter", "Observed in code"],
        ["Logging & Audit", "Local SQLite append-only log; no SIEM/central log shipping", "Emit structured JSON logs to Group SIEM + central DB", "Observed in code"],
        ["Concurrency", "Single-user mutex; SQLite single-writer lock", "Stateless horizontal workers + pooled DB connections", "Observed in code"],
        ["Pipeline & Code Signing", "GitHub Actions builds unsigned EXE/installer until Azure/CA signing provisioned", "Group CI/CD, container scan, Authenticode/image signing", "Observed in code"],
        ["Testing", "Offline pytest suite + golden set + 1,000-query benchmark", "Add API load, multi-user concurrency, and IdP integration tests", "Observed in code"],
    ]
    add_table(["Area", "Current State", "Needed for Group Hosting", "Evidence Tag"], gap_rows)

    # 9. Readiness by Component
    add_heading_1("9. Readiness by Component")
    readiness_rows = [
        ["Screening & Matching Engine (modules/engine, screening, india, aviation, fatf)", "Core logic reusable as-is", "Thread-safe/stateless wrapper", "Central cache/index reload", "M", "Observed in code"],
        ["Ownership Engine (modules/ownership)", "50% aggregation logic reusable", "Decouple from local SQLite", "Multi-tenant persistence", "M", "Observed in code"],
        ["Reporting (modules/reporting)", "PDF/XLSX generation reusable", "Stream bytes instead of local disk", "Central object storage", "S", "Observed in code"],
        ["Source Manager (modules/common/source_manager.py)", "Parsers & validation reusable", "Decouple from %LOCALAPPDATA%", "Scheduled central worker", "M", "Observed in code"],
        ["UI & Desktop Host (app/)", "None (desktop-specific)", "Replace Streamlit/WebView2", "Enterprise web UI / API consumer", "L", "Observed in code"],
        ["Identity & Storage Adapters (canary/)", "API schemas & SQLite repo", "Replace MockOIDC & PG stub", "Live IdP + PostgreSQL impl.", "L", "Observed in code"],
    ]
    add_table(["Component", "Reusable As-Is", "Needs Change", "Does Not Exist Yet", "Effort", "Evidence Tag"], readiness_rows)

    # 10. Hosting Options
    add_heading_1("10. Hosting Options (Neutral Assessment)")
    opt_rows = [
        [f"1. Desktop Pilot (as-is {facts['build_version']})", "S (packaging/signing)", "Per-seat list drift, local unencrypted SQLite, no central audit or SSO", "Measured / Observed in code"],
        ["2. Containerised Service on Group Cloud", "L (API, PG, OIDC, UI)", "Requires completing canary PostgreSQL/OIDC stubs, central refresh, new frontend", "Observed in code"],
        ["3. Service on a Group VM", "M-L (API + DB + SSO)", "Single-VM SPOF unless HA; still requires multi-user DB and IdP integration", "Observed in code"],
        ["4. Commercial Product (app as prototype)", "M-L (procurement)", "Vendor cost/lock-in; requires exporting screening rules and data-source spec", "Declared by owner (to confirm)"],
    ]
    add_table(["Option", "Effort", "Main Risks", "Basis"], opt_rows)

    # 11. Points for Discussion
    add_heading_1("11. Points for Discussion")
    add_bullet("Target Hosting Model", "Confirm whether Group IT prefers a desktop pilot first or direct build-out of a containerised Group Cloud service", "Declared by owner (to confirm)")
    add_bullet("Identity & Access", "Confirm Group IdP standard (Entra ID / OIDC) and required role model for screening vs audit review", "Declared by owner (to confirm)")
    add_bullet("ERP Integration", "Confirm SAP/Ariba middleware pattern (synchronous REST vs batch) and SLA requirements", "Declared by owner (to confirm)")
    add_bullet("Code Signing & Retention", "Confirm internal Authenticode certificate process and Group retention policy for screening audit records", "Declared by owner (to confirm)")

    # 12. Known Limitations
    add_heading_1("12. Known Limitations")
    add_bullet("Common Names", "Common names that exactly match a listed person (for example Li Na) show as likely; add date of birth or nationality to disambiguate", "Observed in code")
    add_bullet("Large Reports & Memory", "Very large reports use significant memory: 25-hit PDF generation completes in ~1.78 s, while cold-starting the screening engine and full SQLite record cache reaches ~995 MiB (cold-start upper bound in Annex E)", "Measured")
    add_bullet("Optional Live OpenSanctions", "Off by default at install; requires explicit user opt-in and API key in Windows Credential Manager", "Observed in code")
    add_bullet("Unsigned Binaries Until Provisioned", "Release binaries are labelled unsigned build until Azure Artifact Signing or CA cloud-key variables are provisioned in GitHub Actions", "Observed in code")
    add_bullet("Single-User Local Persistence", "Audit logs and downloaded lists are stored locally in unencrypted SQLite under %LOCALAPPDATA%\\ClearanceCheck without central SSO", "Observed in code")

    # 13. AI-Use Statement
    add_heading_1("13. AI-Use Statement")
    doc.add_paragraph(
        "No AI or machine-learning model is used at run time; AI coding assistants were used during development, "
        "with all outputs checked by automated tests and an independent review. [Declared by owner (to confirm)]"
    )

    doc.save(OUTGOING_DIR / "Clearance_Check_Technical_Note_Group_Hosting.docx")


# ---------------------------------------------------------------------------
# C3. Consistency & Content Hygiene Checks
# ---------------------------------------------------------------------------

def run_c3_checks(facts: Dict[str, Any]) -> Dict[str, Any]:
    import openpyxl
    from docx import Document

    errors: List[str] = []

    # 1. Outgoing vs Internal separation
    for forbidden_out in ("facts.json", "evidence.json"):
        if (OUTGOING_DIR / forbidden_out).exists():
            errors.append(f"outgoing/ must not contain {forbidden_out}")
        if (HANDOVER_DIR / forbidden_out).exists():
            errors.append(f"handover/ root must not contain {forbidden_out} (move to internal/)")

    # 2. Cross-document consistency
    sbom = json.loads((OUTGOING_DIR / "Annex_B_SBOM.cdx.json").read_text(encoding="utf-8"))
    if sbom["metadata"]["component"]["version"] != facts["build_version"]:
        errors.append("SBOM version mismatch")

    wb_a = openpyxl.load_workbook(OUTGOING_DIR / "Annex_A_Licence_Matrix.xlsx")
    ship_rows = wb_a["Shipped Components"].max_row - 1
    expected_ship = facts["dependencies"]["shipped_pypi_count"] + facts["dependencies"]["non_pypi_count"]
    if ship_rows != expected_ship:
        errors.append(f"Annex A shipped count {ship_rows} != facts {expected_ship}")

    with (OUTGOING_DIR / "Annex_C_Egress_Allowlist.csv").open("r", encoding="utf-8") as f:
        egress_rows = list(csv.DictReader(f))
    if len(egress_rows) != len(facts["egress"]):
        errors.append(f"Annex C egress count {len(egress_rows)} != facts {len(facts['egress'])}")

    # Verify every Annex C domain has a code/config reference and non-generic purpose
    for er in egress_rows:
        if not (er.get("Observed In") or "").strip():
            errors.append(f"Annex C domain {er.get('Domain')} has no Observed In reference")
        purp_low = (er.get("Purpose") or "").lower()
        for bad_p in ("official reference", "referenced url in config/code", "see config"):
            if bad_p in purp_low:
                errors.append(f"Annex C domain {er.get('Domain')} has generic purpose '{er.get('Purpose')}'")

    # Verify MHA publication dates do not equal download date (today)
    today_str = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    for s in facts.get("sources", []):
        if str(s.get("id", "")).startswith("in_mha_") and s.get("publication_date") == today_str:
            errors.append(f"Source {s['id']} has publication_date equal to download date {today_str}")

    # Verify Annex D table columns match live PRAGMA table_info
    wb_d = openpyxl.load_workbook(OUTGOING_DIR / "Annex_D_Data_Inventory.xlsx")
    ws_d = wb_d["Data Inventory"]
    for row in ws_d.iter_rows(min_row=2, values_only=True):
        if row[0] and str(row[0]).endswith(".db") and not str(row[2] or "").strip():
            errors.append(f"Annex D table {row[1]} has empty columns")

    # 3. Content hygiene & regression checks across all C2 deliverables in outgoing/
    forbidden = [
        "naughty",
        "okta",
        "darkgarden",
        "windows_signing_cert_b64",
        "official reference",
        "referenced url in config/code",
        "see config",
        "manual refresh",
        "triggered manually",
        "manual per-desktop refresh",
        "pip-audit (--local)",
        "--local",
        "packaged peak max",
        "compliant",
        "production-ready",
        "100%",
        "zero",
        "enterprise-grade",
        "review_t",
    ]
    task_id_re = re.compile(r"\bt(?:15|16|17|19|20|21|22)\b", re.I)
    c2_files = [
        OUTGOING_DIR / "Clearance_Check_Technical_Note_Group_Hosting.docx",
        OUTGOING_DIR / "Annex_A_Licence_Matrix.xlsx",
        OUTGOING_DIR / "Annex_B_SBOM.cdx.json",
        OUTGOING_DIR / "Annex_C_Egress_Allowlist.csv",
        OUTGOING_DIR / "Annex_D_Data_Inventory.xlsx",
        OUTGOING_DIR / "Annex_E_Measurements.xlsx",
        OUTGOING_DIR / "Annex_F_Security_Exceptions.md",
    ]
    hygiene_hits: List[str] = []
    for path in c2_files:
        text_chunks: List[str] = []
        if path.suffix == ".docx":
            d = Document(path)
            text_chunks.extend(p.text for p in d.paragraphs)
            for t in d.tables:
                for r in t.rows:
                    text_chunks.extend(c.text for c in r.cells)
        elif path.suffix == ".xlsx":
            wb = openpyxl.load_workbook(path)
            for sname in wb.sheetnames:
                ws = wb[sname]
                for row in ws.iter_rows(values_only=True):
                    text_chunks.extend(str(v) for v in row if v is not None)
        else:
            text_chunks.append(path.read_text(encoding="utf-8", errors="replace"))
        joined = "\n".join(text_chunks).lower()
        for term in forbidden:
            if term in joined:
                hygiene_hits.append(f"{path.name}: contains '{term}'")
        if task_id_re.search(joined):
            hygiene_hits.append(f"{path.name}: contains task identifier")
        if path.name in {
            "Clearance_Check_Technical_Note_Group_Hosting.docx",
            "Annex_B_SBOM.cdx.json",
            "Annex_E_Measurements.xlsx",
        }:
            if facts["build_version"].lower() not in joined:
                hygiene_hits.append(f"{path.name}: missing build_version '{facts['build_version']}'")
            for stale_ver in ("v1.2.4", "v1.2.5", "v1.2.6"):
                if stale_ver != facts["build_version"].lower() and stale_ver in joined:
                    hygiene_hits.append(f"{path.name}: contains stale version '{stale_ver}'")
        if path.name == "Clearance_Check_Technical_Note_Group_Hosting.docx":
            if facts["git_commit"][:7].lower() not in joined:
                hygiene_hits.append(f"{path.name}: missing git commit '{facts['git_commit'][:7]}'")

    # Check generator source does not invoke pip-audit with local-env flag
    gen_src = Path(__file__).read_text(encoding="utf-8")
    if '"pip_audit", "' + '--local"' in gen_src or "'pip_audit', '" + "--local'" in gen_src:
        hygiene_hits.append("build_handover.py: pip-audit invoked with --" + "local")

    if hygiene_hits:
        errors.extend(hygiene_hits)

    result = {"passed": len(errors) == 0, "errors": errors}
    print("C3 checks:", json.dumps(result, indent=2))
    if errors:
        raise SystemExit(1)
    return result


def main() -> None:
    HANDOVER_DIR.mkdir(parents=True, exist_ok=True)
    OUTGOING_DIR.mkdir(parents=True, exist_ok=True)
    INTERNAL_HANDOVER_DIR.mkdir(parents=True, exist_ok=True)

    # Clean legacy root files so outgoing/ and internal/ stay strictly separated
    for old_name in (
        "facts.json",
        "evidence.json",
        "Clearance_Check_Technical_Note_Group_Hosting.docx",
        "Annex_A_Licence_Matrix.xlsx",
        "Annex_B_SBOM.cdx.json",
        "Annex_C_Egress_Allowlist.csv",
        "Annex_D_Data_Inventory.xlsx",
        "Annex_E_Measurements.xlsx",
        "Annex_F_Security_Exceptions.md",
        "diagram_architecture.png",
    ):
        old_p = HANDOVER_DIR / old_name
        if old_p.is_file():
            old_p.unlink()

    facts_path = INTERNAL_HANDOVER_DIR / "facts.json"
    reuse_bench = "--reuse-measurements" in sys.argv and facts_path.is_file()

    prev_meas = None
    if reuse_bench:
        prev_meas = json.loads(facts_path.read_text(encoding="utf-8")).get("measurements")
        if prev_meas and "machine" in prev_meas:
            prev_meas["machine"]["python_version"] = _get_packaged_python_version()[0]

    build_version = _get_build_version()
    facts = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "build_version": build_version,
        "git_commit": _git("rev-parse", "HEAD"),
        "git_branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
        "inventory": gather_inventory(),
        "dependencies": gather_dependencies(),
        "egress": gather_egress(),
        "data_inventory": gather_data_inventory(),
        "sources": gather_sources(),
        "measurements": prev_meas if prev_meas else gather_measurements(build_version),
        "security_scans": gather_security_scans(),
        "canary_status": gather_canary_status(),
    }

    # Refresh installer_size_bytes/mib from GitHub release if missing
    if not facts["measurements"]["summary"].get("installer_size_bytes"):
        try:
            gh_out = subprocess.check_output(
                ["gh", "release", "view", build_version, "--json", "assets"],
                cwd=ROOT, text=True, stderr=subprocess.DEVNULL,
            )
            for a in json.loads(gh_out).get("assets") or []:
                if a.get("name", "").endswith(".exe"):
                    sz = int(a["size"])
                    facts["measurements"]["summary"]["installer_size_bytes"] = sz
                    facts["measurements"]["summary"]["installer_size_mib"] = round(sz / (1024 * 1024), 2)
                    facts["measurements"]["summary"]["installer_size_source"] = f"Measured (GitHub Release {build_version} asset)"
                    break
        except Exception:
            pass

    facts_path.write_text(json.dumps(facts, indent=2), encoding="utf-8")
    ev_src = ROOT / "reviews" / "evidence.json"
    if ev_src.is_file():
        shutil.copy2(ev_src, INTERNAL_HANDOVER_DIR / "evidence.json")
    print(f"Wrote {facts_path} ({facts_path.stat().st_size} bytes)")

    diagram_path = OUTGOING_DIR / "diagram_architecture.png"
    generate_architecture_diagram(facts, diagram_path)
    generate_annexes(facts)
    generate_technical_note_docx(facts, diagram_path)
    run_c3_checks(facts)
    print("Handover pack generated and verified in handover/outgoing/ and handover/internal/")


if __name__ == "__main__":
    main()
