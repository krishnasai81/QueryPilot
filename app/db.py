"""
db.py — the ONE way the app opens the analytics database at runtime.

DuckDB refuses to open the same file in one process with *different*
configurations (e.g. a plain read-only connection alongside a duckdb-engine /
SQLAlchemy one). Under concurrent API requests that produced intermittent 500s.
Every runtime read therefore goes through ro_connect(): plain duckdb, read-only,
identical config, no exclusive write lock.
"""

from __future__ import annotations

import duckdb

from app.schema_extractor import DB_PATH


def ro_connect(db_path: str = DB_PATH) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(db_path, read_only=True)


def ensure_database(db_path: str = DB_PATH) -> None:
    """Build the sample database if it doesn't exist yet."""
    import os

    if not os.path.exists(db_path):
        from app.db_setup import build_database

        build_database(db_path)
