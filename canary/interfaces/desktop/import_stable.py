"""Side-by-side data isolation and read-only import from stable ClearanceCheck."""
import hashlib
import os
from pathlib import Path
from typing import Any, Dict

from canary.adapters.storage.migrations.import_v1_migration import import_v1_database
from canary.adapters.storage.sqlite_repo import SQLiteRepository


def get_stable_data_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return base / "ClearanceCheck"


def get_canary_data_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return base / "ClearanceCheckCanary"


def compute_file_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def import_copy_of_stable_data(source_db_path: Path, target_db_path: Path) -> Dict[str, Any]:
    """Read-only copy of stable SQLite data into Canary v2 schema."""
    src = Path(source_db_path)
    dst = Path(target_db_path)
    hash_before = compute_file_sha256(src)
    repo = SQLiteRepository(dst)
    with repo.connection() as conn:
        counts = import_v1_database(src, conn)
    hash_after = compute_file_sha256(src)
    return {
        "status": "SUCCESS",
        "imported_counts": counts,
        "stable_file_verified_unaltered": (hash_before == hash_after),
    }
