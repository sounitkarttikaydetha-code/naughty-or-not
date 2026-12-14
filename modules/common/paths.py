"""
Standard path resolution for Clearance Check.
Handles data directories, %LOCALAPPDATA% storage, bundled seed lists, and settings.
"""

from datetime import datetime, timezone
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Optional

_logger = logging.getLogger(__name__)
_LAST_MIGRATION_ERROR: Optional[str] = None
_MIGRATION_OLD_MARKER = ".migrated_to_clearancecheck"
_MIGRATION_NEW_MARKER = ".migrated_from_naughty_or_not"


def get_last_migration_error() -> Optional[str]:
    """Return error message if one-time legacy data migration failed and fell back to legacy folder."""
    return _LAST_MIGRATION_ERROR


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def migrate_legacy_data_dir(old_dir: Path, new_dir: Path) -> Path:
    """
    One-time copy-and-verify migration from %LOCALAPPDATA%\\NaughtyOrNot to %LOCALAPPDATA%\\ClearanceCheck.
    Never deletes old_dir; falls back to old_dir on any error.
    """
    global _LAST_MIGRATION_ERROR
    if not old_dir.is_dir():
        new_dir.mkdir(parents=True, exist_ok=True)
        return new_dir
    if (old_dir / _MIGRATION_OLD_MARKER).is_file() or (new_dir / _MIGRATION_NEW_MARKER).is_file():
        new_dir.mkdir(parents=True, exist_ok=True)
        return new_dir

    try:
        src_files = [p for p in old_dir.rglob("*") if p.is_file() and p.name != _MIGRATION_OLD_MARKER]
        new_dir.mkdir(parents=True, exist_ok=True)
        copied = 0
        for src in src_files:
            rel = src.relative_to(old_dir)
            dst = new_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            if _sha256_file(src) != _sha256_file(dst):
                raise IOError(f"SHA-256 verification failed after copying {rel}")
            if dst.suffix.lower() == ".db":
                con = sqlite3.connect(str(dst), timeout=10.0)
                try:
                    row = con.execute("PRAGMA integrity_check;").fetchone()
                    if not row or str(row[0]).lower() != "ok":
                        raise IOError(f"SQLite PRAGMA integrity_check failed for {rel}: {row}")
                finally:
                    con.close()
            copied += 1

        if copied != len(src_files):
            raise IOError(f"File count mismatch: expected {len(src_files)}, copied {copied}")

        meta = {
            "migrated_at": datetime.now(timezone.utc).isoformat(),
            "source": str(old_dir),
            "target": str(new_dir),
            "file_count": copied,
            "verified": True,
        }
        (old_dir / _MIGRATION_OLD_MARKER).write_text(json.dumps(meta, indent=2), encoding="utf-8")
        (new_dir / _MIGRATION_NEW_MARKER).write_text(json.dumps(meta, indent=2), encoding="utf-8")
        _LAST_MIGRATION_ERROR = None
        return new_dir
    except Exception as exc:
        _LAST_MIGRATION_ERROR = f"Data folder migration from '{old_dir}' to '{new_dir}' failed ({exc}); using existing folder '{old_dir}'."
        _logger.warning(_LAST_MIGRATION_ERROR)
        return old_dir


def get_base_dir() -> Path:
    """Return the base directory of the installed application or repository."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass and Path(meipass).is_dir():
            return Path(meipass)
        exe_parent = Path(sys.executable).resolve().parent
        if (exe_parent / "_internal").is_dir():
            return exe_parent / "_internal"
        return exe_parent
    return Path(__file__).resolve().parent.parent.parent


def get_app_data_dir() -> Path:
    """
    Return the per-user data directory (%LOCALAPPDATA%\\ClearanceCheck).
    Uses NAUGHTY_DATA_DIR environment variable if specified.
    """
    override = os.environ.get("NAUGHTY_DATA_DIR")
    if not override and os.environ.get("DEPLOYMENT_MODE", "").lower() == "server":
        override = os.environ.get("CANARY_DATA_DIR") or os.environ.get("CLEARANCE_CHECK_DATA_DIR")
    if override:
        p = Path(override)
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return p

    # If running in development without frozen flag and local data/ exists and no env override,
    # and not running desktop launcher, we can default to repo root for dev/test compatibility.
    if not getattr(sys, "frozen", False) and not os.environ.get("NAUGHTY_DESKTOP_MODE"):
        repo_data = get_base_dir() / "data"
        if repo_data.is_dir():
            return get_base_dir()

    # Portable mode: if .portable or portable.dat exists in application directory
    base = get_base_dir()
    if (base / ".portable").exists() or (base / "portable.dat").exists():
        app_dir = base / "data"
        app_dir.mkdir(parents=True, exist_ok=True)
        return app_dir

    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        new_dir = Path(local_app) / "ClearanceCheck"
        old_dir = Path(local_app) / "NaughtyOrNot"
        app_dir = migrate_legacy_data_dir(old_dir, new_dir)
    else:
        app_dir = Path.home() / ".clearance_check"
    app_dir.mkdir(parents=True, exist_ok=True)
    return app_dir


def get_lists_dir() -> Path:
    """Directory holding downloaded or active sanction lists."""
    override = os.environ.get("NAUGHTY_LISTS_DIR") or os.environ.get("CANARY_LISTS_DIR")
    if override:
        p = Path(override)
    else:
        p = get_app_data_dir() / "lists"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return p


def get_logs_dir() -> Path:
    """Directory holding append-only audit database and logs."""
    override = os.environ.get("NAUGHTY_LOGS_DIR")
    if override:
        p = Path(override)
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return p
    p = get_app_data_dir() / "logs"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return p


def get_reports_dir() -> Path:
    """Directory holding generated PDF and Excel reports."""
    override = os.environ.get("NAUGHTY_REPORTS_DIR")
    if override:
        p = Path(override)
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return p
    p = get_app_data_dir() / "reports"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return p


def get_cache_dir() -> Path:
    """Directory holding binary index caches."""
    override = os.environ.get("NAUGHTY_CACHE_DIR")
    if override:
        p = Path(override)
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return p
    p = get_app_data_dir() / "cache"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return p


def get_index_db_path() -> Path:
    """Path to SQLite raw search index."""
    override = os.environ.get("NAUGHTY_INDEX_DB_PATH")
    if override:
        return Path(override)
    # In development mode, check repo data/raw_index.db first
    if os.environ.get("DEPLOYMENT_MODE", "").lower() != "server" and not getattr(sys, "frozen", False) and not os.environ.get("NAUGHTY_DESKTOP_MODE"):
        repo_index = get_base_dir() / "data" / "raw_index.db"
        if repo_index.is_file():
            return repo_index
    return get_app_data_dir() / "raw_index.db"


def get_settings_path() -> Path:
    """Path to application settings JSON."""
    return get_app_data_dir() / "settings.json"


def get_seed_data_dir() -> Path:
    """Path to bundled seed lists bundled with the installer."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            cand = Path(meipass) / "data"
            if cand.is_dir():
                return cand
        exe_parent = Path(sys.executable).resolve().parent
        cand_internal = exe_parent / "_internal" / "data"
        if cand_internal.is_dir():
            return cand_internal
        cand2 = exe_parent / "data"
        if cand2.is_dir():
            return cand2
    base = get_base_dir()
    if (base / "data").is_dir():
        return base / "data"
    if (base / "_internal" / "data").is_dir():
        return base / "_internal" / "data"
    return base / "data"
