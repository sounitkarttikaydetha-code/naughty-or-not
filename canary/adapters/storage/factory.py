"""Repository factory selecting SQLite (desktop) or PostgreSQL (server)."""
import os
from pathlib import Path
from typing import Optional

from canary.adapters.storage.sqlite_repo import SQLiteRepository


def create_repository(data_dir: Path, database_url: Optional[str] = None):
    db_url = (database_url or os.environ.get("CANARY_DATABASE_URL") or os.environ.get("DATABASE_URL") or "").strip()
    if db_url.startswith("postgresql"):
        from canary.adapters.storage.postgres_repo import PostgresRepository
        return PostgresRepository(db_url)
    return SQLiteRepository(Path(data_dir) / "canary.db")
