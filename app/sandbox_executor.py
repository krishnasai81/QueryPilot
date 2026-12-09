"""
sandbox_executor.py
---------------------
Phase 2, Steps 3-4: Query sandboxing + execution layer.

Two independent layers of defense: (1) guardrails approved the query,
(2) execution happens on a READ-ONLY DuckDB connection inside a transaction
that is always rolled back — so even a guardrail bug can't mutate data.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import duckdb
import pandas as pd
from sqlalchemy.engine import Engine

from app.db import ro_connect
from app.guardrails import GuardrailConfig, GuardrailResult, apply_guardrails
from app.schema_extractor import DB_PATH
from app.sql_validator import SyntaxCheckResult, validate_syntax


@dataclass
class ExecutionResult:
    success: bool
    sql_executed: str | None
    dataframe: pd.DataFrame | None
    execution_time_ms: float | None
    row_count: int | None
    explain_plan: str | None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _get_explain_plan(sql: str, db_path: str) -> str | None:
    try:
        with ro_connect(db_path) as con:
            rows = con.execute(f"EXPLAIN {sql.rstrip(';')}").fetchall()
        return "\n".join(str(r[1]) if len(r) > 1 else str(r) for r in rows)
    except Exception:
        return None


def execute_query(
    sql: str,
    db_path: str = DB_PATH,
    guardrail_config: GuardrailConfig | None = None,
    row_cap: int = 1000,
    engine: Engine | None = None,
) -> ExecutionResult:
    # Step 1: syntax check
    syntax: SyntaxCheckResult = validate_syntax(sql)
    if not syntax.is_valid:
        return ExecutionResult(
            success=False, sql_executed=None, dataframe=None,
            execution_time_ms=None, row_count=None, explain_plan=None,
            errors=[f"Syntax check failed: {e}" for e in syntax.errors],
        )

    # Step 2: guardrails (EXPLAIN runs on a plain read-only DuckDB connection).
    guard: GuardrailResult = apply_guardrails(sql, config=guardrail_config, db_path=db_path if engine is None else None)

    if not guard.allowed:
        return ExecutionResult(
            success=False, sql_executed=guard.sql, dataframe=None,
            execution_time_ms=None, row_count=None, explain_plan=None,
            errors=guard.blocked_reasons, warnings=guard.warnings,
        )

    final_sql = guard.sql
    explain_plan = _get_explain_plan(final_sql, db_path) if engine is None else None

    # Steps 3+4: sandboxed execution. External databases must use a
    # dedicated read-only database account; PostgreSQL also gets a
    # transaction-level READ ONLY guarantee here.
    try:
        start = time.perf_counter()
        if engine is None:
            with ro_connect(db_path) as con:
                con.execute("BEGIN TRANSACTION")
                try:
                    df = con.execute(final_sql).fetchdf()
                finally:
                    con.execute("ROLLBACK")
        else:
            from sqlalchemy import text
            with engine.connect() as con:
                trans = con.begin()
                try:
                    if engine.dialect.name == "postgresql":
                        con.exec_driver_sql("SET TRANSACTION READ ONLY")
                        con.exec_driver_sql("SET LOCAL statement_timeout = '15000ms'")
                    result = con.exec_driver_sql(final_sql)
                    if not result.returns_rows:
                        raise ValueError("Only read-only SELECT queries are supported.")
                    rows = result.fetchmany(row_cap + 1)
                    df = pd.DataFrame([dict(row._mapping) for row in rows])
                finally:
                    trans.rollback()
        elapsed_ms = (time.perf_counter() - start) * 1000

        capped_df = df.head(row_cap)
        warnings = list(guard.warnings)
        if len(df) > row_cap:
            if engine is None:
                warnings.append(f"Result truncated to {row_cap} rows (query returned {len(df)}).")
            else:
                warnings.append(f"Result capped at {row_cap} rows; additional matching rows may exist.")

        return ExecutionResult(
            success=True, sql_executed=final_sql, dataframe=capped_df,
            execution_time_ms=round(elapsed_ms, 2), row_count=min(len(df), row_cap) if engine is not None else len(df),
            explain_plan=explain_plan, errors=[], warnings=warnings,
        )
    except Exception as e:
        message = ("Execution failed. Check the SQL dialect, read-only database permissions, and database availability."
                   if engine is not None else f"Execution error: {e}")
        return ExecutionResult(
            success=False, sql_executed=final_sql, dataframe=None,
            execution_time_ms=None, row_count=None, explain_plan=explain_plan,
            errors=[message], warnings=guard.warnings,
        )
