"""
schema_extractor.py
--------------------
Phase 1, Step 1: Auto-extract the database schema.

Uses SQLAlchemy's Inspector to introspect a live database connection and
produce a structured representation the LLM can consume: tables, columns
(with types), primary/foreign keys, and sample values for low-cardinality
("categorical") columns so the model can disambiguate filters like
status = 'completed' vs 'Completed'.

This is deliberately backend-agnostic: point SCHEMA_DB_URL at Postgres in
production; DuckDB is used here so the project runs standalone.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

DB_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "data", "shop.duckdb")
)
DEFAULT_DB_URL = f"duckdb:///{DB_PATH}"

# Columns with fewer distinct values than this are treated as categorical
# and get their distinct values pulled for the prompt (e.g. status, country).
CATEGORICAL_DISTINCT_THRESHOLD = 15
SAMPLE_VALUE_ROW_LIMIT = 5_000  # cap the COUNT/DISTINCT scan cost on huge tables


@dataclass
class ColumnInfo:
    name: str
    type: str
    nullable: bool
    is_primary_key: bool = False
    foreign_key: str | None = None          # "table.column" if this col is an FK
    sample_values: list[Any] = field(default_factory=list)
    description: str | None = None          # filled in from a business glossary, if any


@dataclass
class TableInfo:
    name: str
    columns: list[ColumnInfo] = field(default_factory=list)
    description: str | None = None

    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]


@dataclass
class DatabaseSchema:
    tables: dict[str, TableInfo] = field(default_factory=dict)

    def as_text_blocks(self) -> dict[str, str]:
        """Render each table as a compact text block, keyed by table name.

        Kept separate per-table (rather than one giant string) so
        schema_filter.py can select a subset of these blocks per question.
        """
        blocks = {}
        for name, table in self.tables.items():
            lines = [f"TABLE {name}" + (f" -- {table.description}" if table.description else "")]
            for col in table.columns:
                flags = []
                if col.is_primary_key:
                    flags.append("PK")
                if col.foreign_key:
                    flags.append(f"FK -> {col.foreign_key}")
                if not col.nullable:
                    flags.append("NOT NULL")
                flag_str = f" [{', '.join(flags)}]" if flags else ""
                desc_str = f"  -- {col.description}" if col.description else ""
                sample_str = ""
                if col.sample_values:
                    sample_str = f"  (sample values: {col.sample_values})"
                lines.append(f"  - {col.name}: {col.type}{flag_str}{sample_str}{desc_str}")
            blocks[name] = "\n".join(lines)
        return blocks


# ---------------------------------------------------------------------------
# Business glossary: free-text descriptions for tables/columns that aren't
# self-explanatory from names/types alone. Wired into Step 2's prompt too.
# ---------------------------------------------------------------------------
BUSINESS_GLOSSARY: dict[str, str] = {
    "orders.status": (
        "Order lifecycle state. 'completed' orders count toward revenue; "
        "'cancelled' and 'refunded' should generally be excluded from revenue figures."
    ),
    "products.unit_price": "List/catalog price. Not necessarily what the customer paid.",
    "products.cost_price": "What the product costs the business — use for profit/margin questions.",
    "order_items.unit_price_at_sale": (
        "Actual price charged for that line item at time of sale (may include discounts). "
        "Use this, not products.unit_price, when computing revenue."
    ),
    "customers.is_active": "Whether the customer account is currently active (not churned/deleted).",
}


def _get_sample_values(engine: Engine, table: str, column: str) -> list[Any]:
    """Return distinct values for a column if it looks categorical, else []."""
    with engine.connect() as conn:
        try:
            distinct_count = conn.execute(
                text(
                    f'SELECT COUNT(DISTINCT "{column}") FROM '
                    f'(SELECT "{column}" FROM "{table}" LIMIT {SAMPLE_VALUE_ROW_LIMIT}) t'
                )
            ).scalar()
        except Exception:
            return []

        if distinct_count is None or distinct_count > CATEGORICAL_DISTINCT_THRESHOLD:
            return []

        rows = conn.execute(
            text(f'SELECT DISTINCT "{column}" FROM "{table}" LIMIT {CATEGORICAL_DISTINCT_THRESHOLD}')
        ).fetchall()
        return sorted([r[0] for r in rows if r[0] is not None], key=str)


def _duckdb_pk_fallback(engine: Engine) -> dict[str, set[str]]:
    """DuckDB's SQLAlchemy dialect doesn't reliably report PK constraints
    through inspector.get_pk_constraint(), so for duckdb:// URLs we pull
    them directly from duckdb_constraints(). Returns {table: {pk_columns}}.
    """
    if not str(engine.url).startswith("duckdb"):
        return {}
    pk_map: dict[str, set[str]] = {}
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT table_name, constraint_column_names FROM duckdb_constraints() "
                "WHERE constraint_type = 'PRIMARY KEY'"
            )
        ).fetchall()
        for table_name, cols in rows:
            pk_map[table_name] = set(cols)
    return pk_map


def _extract_duckdb_native(db_path: str) -> DatabaseSchema:
    """Read DuckDB's own catalog directly (duckdb_columns / duckdb_constraints).

    SQLAlchemy's Postgres-style reflection is brittle against DuckDB (newer
    SQLAlchemy/duckdb-engine combos fail with 'REGCLASS does not exist'), so for
    DuckDB we bypass the Inspector entirely. Non-DuckDB databases still use the
    SQLAlchemy Inspector path in extract_schema().
    """
    import duckdb

    schema = DatabaseSchema()
    con = duckdb.connect(db_path, read_only=True)
    try:
        pk_map, fk_map = {}, {}
        for table, ctype, cols, ref_table, ref_cols in con.execute(
            "SELECT table_name, constraint_type, constraint_column_names, referenced_table, "
            "referenced_column_names FROM duckdb_constraints() WHERE schema_name = 'main'"
        ).fetchall():
            if ctype == "PRIMARY KEY":
                pk_map.setdefault(table, set()).update(cols)
            elif ctype == "FOREIGN KEY":
                for local, ref in zip(cols, ref_cols):
                    fk_map.setdefault(table, {})[local] = f"{ref_table}.{ref}"

        tables = [r[0] for r in con.execute(
            "SELECT table_name FROM duckdb_tables() WHERE schema_name = 'main' ORDER BY table_name").fetchall()]
        for table in tables:
            info = TableInfo(name=table)
            for col_name, data_type, nullable in con.execute(
                "SELECT column_name, data_type, is_nullable FROM duckdb_columns() "
                "WHERE schema_name = 'main' AND table_name = ? ORDER BY column_index", [table]
            ).fetchall():
                samples = []
                try:
                    distinct_count = con.execute(
                        f'SELECT COUNT(DISTINCT "{col_name}") FROM '
                        f'(SELECT "{col_name}" FROM "{table}" LIMIT {SAMPLE_VALUE_ROW_LIMIT})'
                    ).fetchone()[0]
                    if distinct_count is not None and distinct_count <= CATEGORICAL_DISTINCT_THRESHOLD:
                        rows = con.execute(
                            f'SELECT DISTINCT "{col_name}" FROM "{table}" LIMIT {CATEGORICAL_DISTINCT_THRESHOLD}'
                        ).fetchall()
                        samples = sorted([r[0] for r in rows if r[0] is not None], key=str)
                except Exception:
                    samples = []
                info.columns.append(ColumnInfo(
                    name=col_name, type=str(data_type), nullable=bool(nullable),
                    is_primary_key=col_name in pk_map.get(table, set()),
                    foreign_key=fk_map.get(table, {}).get(col_name),
                    sample_values=samples,
                    description=BUSINESS_GLOSSARY.get(f"{table}.{col_name}"),
                ))
            schema.tables[table] = info
    finally:
        con.close()
    return schema


def extract_schema(db_url: str = DEFAULT_DB_URL, engine: Engine | None = None, include_samples: bool = True) -> DatabaseSchema:
    """Introspect `db_url` and return a DatabaseSchema.

    This is the function the rest of the pipeline (prompt constructor,
    schema filter) depends on. Swap db_url to a Postgres DSN in production;
    nothing downstream needs to change.
    """
    # Introspection is read-only work. For DuckDB specifically, opening the
    # connection read_only avoids grabbing the exclusive file lock a normal
    # connection takes — important since this runs at API startup and can
    # otherwise collide with the sandboxed executor's own connection
    # (especially on Windows, where the OS enforces file locks strictly).
    if engine is None and db_url.startswith("duckdb"):
        return _extract_duckdb_native(db_url.replace("duckdb:///", "", 1))

    owns_engine = engine is None
    if engine is None:
        engine = create_engine(db_url, pool_pre_ping=True, hide_parameters=True)
    inspector = inspect(engine)
    duckdb_pk_fallback = _duckdb_pk_fallback(engine) if str(engine.url).startswith("duckdb") else {}

    schema = DatabaseSchema()

    for table_name in inspector.get_table_names():
        pk_cols = set(inspector.get_pk_constraint(table_name).get("constrained_columns", []) or [])
        if not pk_cols:
            pk_cols = duckdb_pk_fallback.get(table_name, set())

        fk_map: dict[str, str] = {}
        for fk in inspector.get_foreign_keys(table_name):
            referred_table = fk.get("referred_table")
            referred_cols = fk.get("referred_columns", [])
            for local_col, ref_col in zip(fk.get("constrained_columns", []), referred_cols):
                fk_map[local_col] = f"{referred_table}.{ref_col}"

        table_info = TableInfo(name=table_name)

        for col in inspector.get_columns(table_name):
            col_name = col["name"]
            glossary_key = f"{table_name}.{col_name}"
            sample_values = _get_sample_values(engine, table_name, col_name) if include_samples else []

            table_info.columns.append(
                ColumnInfo(
                    name=col_name,
                    type=str(col["type"]),
                    nullable=col.get("nullable", True),
                    is_primary_key=col_name in pk_cols,
                    foreign_key=fk_map.get(col_name),
                    sample_values=sample_values,
                    description=BUSINESS_GLOSSARY.get(glossary_key),
                )
            )

        schema.tables[table_name] = table_info

    if owns_engine:
        engine.dispose()
    return schema


if __name__ == "__main__":
    schema = extract_schema()
    for name, block in schema.as_text_blocks().items():
        print(block)
        print()
