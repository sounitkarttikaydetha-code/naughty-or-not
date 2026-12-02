"""Lightweight SQLite schema migration runner."""
import sqlite3
from typing import Callable, Dict, List, Tuple

_MIGRATIONS: Dict[int, Tuple[Callable[[sqlite3.Connection], None], Callable[[sqlite3.Connection], None]]] = {}


def register_migration(
    version: int,
    up_fn: Callable[[sqlite3.Connection], None],
    down_fn: Callable[[sqlite3.Connection], None],
) -> None:
    _MIGRATIONS[version] = (up_fn, down_fn)


def _ensure_migrations_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        """
    )


def migrate_up(conn: sqlite3.Connection) -> List[int]:
    """Apply all pending migrations in ascending version order."""
    _ensure_migrations_table(conn)
    applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    newly_applied: List[int] = []
    for ver in sorted(_MIGRATIONS.keys()):
        if ver not in applied:
            up_fn, _ = _MIGRATIONS[ver]
            up_fn(conn)
            conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (ver,))
            newly_applied.append(ver)
    conn.commit()
    return newly_applied


def migrate_down(conn: sqlite3.Connection, target_version: int = 0) -> List[int]:
    """Roll back migrations down to target_version in descending order."""
    _ensure_migrations_table(conn)
    applied = sorted(
        (r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()),
        reverse=True,
    )
    rolled_back: List[int] = []
    for ver in applied:
        if ver > target_version and ver in _MIGRATIONS:
            _, down_fn = _MIGRATIONS[ver]
            down_fn(conn)
            conn.execute("DELETE FROM schema_migrations WHERE version = ?", (ver,))
            rolled_back.append(ver)
    conn.commit()
    return rolled_back
