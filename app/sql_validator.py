"""
sql_validator.py
-----------------
Phase 2, Step 1 (cont.): Validate SQL syntax with sqlparse — exactly one SELECT statement.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlparse
from sqlparse.sql import Statement
from sqlparse.tokens import DDL, DML


@dataclass
class SyntaxCheckResult:
    is_valid: bool
    statement_count: int
    statement_type: str | None
    errors: list[str]


def _get_statement_type(stmt: Statement) -> str:
    for token in stmt.tokens:
        if token.ttype in (DML, DDL):
            return token.value.upper()
    first = stmt.token_first(skip_cm=True)
    return first.value.upper() if first else "UNKNOWN"


def validate_syntax(sql: str) -> SyntaxCheckResult:
    errors: list[str] = []
    sql = sql.strip()

    if not sql:
        return SyntaxCheckResult(False, 0, None, ["Empty SQL string."])

    try:
        parsed = sqlparse.parse(sql)
    except Exception as e:
        return SyntaxCheckResult(False, 0, None, [f"Parser error: {e}"])

    statements = [s for s in parsed if s.token_first(skip_cm=True) is not None]

    if len(statements) == 0:
        return SyntaxCheckResult(False, 0, None, ["No parseable SQL statement found."])

    if len(statements) > 1:
        errors.append(
            f"Expected exactly one statement, found {len(statements)}. "
            "Statement stacking is not allowed (guardrail against 'SELECT 1; DROP TABLE x;')."
        )

    stmt_type = _get_statement_type(statements[0])
    # WITH ... SELECT (CTE) queries are legitimate read-only SELECTs.
    if stmt_type not in ("SELECT", "WITH"):
        errors.append(f"Expected a SELECT statement, got '{stmt_type}'.")

    return SyntaxCheckResult(
        is_valid=(len(errors) == 0),
        statement_count=len(statements),
        statement_type=stmt_type,
        errors=errors,
    )
