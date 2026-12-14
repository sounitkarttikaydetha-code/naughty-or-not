"""Shared pytest configuration: default to pinned lists_snapshot unless --live is passed."""

import os
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT_DIR = ROOT / "tests" / "fixtures" / "lists_snapshot"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--live",
        action="store_true",
        default=False,
        help="Run against live data/raw files and live-data tests instead of tests/fixtures/lists_snapshot",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "live: marks tests that require live data/raw or live network (run with --live)")
    if not config.getoption("--live"):
        if SNAPSHOT_DIR.is_dir():
            os.environ["NAUGHTY_RAW_DIR"] = str(SNAPSHOT_DIR)
            snap_db = ROOT / ".pytest_cache" / "snapshot_raw_index.db"
            os.environ["NAUGHTY_INDEX_DB_PATH"] = str(snap_db)
            os.environ.setdefault("NAUGHTY_CACHE_DIR", str(ROOT / ".pytest_cache" / "snapshot_cache"))
            try:
                import modules.raw_search.indexer as _idx
                _idx.RAW_DIR = SNAPSHOT_DIR
                _idx.INDEX_DB_PATH = snap_db
            except ImportError:
                pass


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--live"):
        return
    skip_live = pytest.mark.skip(reason="need --live option to run live-data tests")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


@pytest.fixture(scope="session", autouse=True)
def _ensure_snapshot_raw_index(request: pytest.FixtureRequest) -> None:
    """Build the SQLite FTS5 raw index from the pinned snapshot if not --live."""
    if request.config.getoption("--live"):
        return
    snap_db = Path(os.environ.get("NAUGHTY_INDEX_DB_PATH", str(ROOT / ".pytest_cache" / "snapshot_raw_index.db")))
    if not snap_db.is_file() or snap_db.stat().st_size == 0:
        snap_db.parent.mkdir(parents=True, exist_ok=True)
        from modules.raw_search.indexer import build_full_raw_index
        build_full_raw_index(db_path=snap_db, force=True)
