"""
guardrails.py
--------------
Phase 2, Step 2: Guardrail middleware. Every generated query passes through
here BEFORE execution. Each rule is configurable; every block is logged.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import sqlparse
from sqlparse.sql import Parenthesis
from sqlparse.tokens import DDL, DML, Keyword

logger = logging.getLogger("guardrails")
logging.basicConfig(level=logging.INFO)


@dataclass
class GuardrailConfig:
    block_ddl: bool = True
    block_dml_writes: bool = True
    default_row_limit: int = 1000
    max_subquery_depth: int = 3
    max_estimated_rows_scanned: int | None = 200_000  # None disables the EXPLAIN check
    blocked_keywords: tuple[str, ...] = (
        "DROP", "ALTER", "TRUNCATE", "CREATE",
        "INSERT", "UPDATE", "DELETE", "MERGE", "REPLACE",
        "GRANT", "REVOKE",
        "ATTACH", "DETACH", "COPY", "EXPORT", "IMPORT",
        "PRAGMA", "SET", "INSTALL", "LOAD", "CALL",
    )
    # DuckDB table functions that read local files / URLs. A read-only DB
    # connection does NOT stop these, so they are blocked explicitly.
    blocked_functions: tuple[str, ...] = (
        "read_csv", "read_csv_auto", "read_parquet", "read_json", "read_json_auto",
        "read_ndjson", "read_text", "read_blob", "glob", "parquet_scan", "csv_scan",
        "sniff_csv", "parquet_metadata", "duckdb_secrets", "getenv",
    )


@dataclass
class GuardrailResult:
    allowed: bool
    sql: str
    blocked_reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _contains_blocked_keyword(sql: str, blocked_keywords: tuple[str, ...]) -> str | None:
    for statement in sqlparse.parse(sql):
        for token in statement.flatten():
            if token.ttype in (DDL, DML, Keyword) and token.value.upper() in blocked_keywords:
                return token.value.upper()
    return None


def _max_subquery_depth(sql: str) -> int:
    def depth(token, current: int) -> int:
        deepest = current
        if isinstance(token, Parenthesis):
            if "SELECT" in token.value.upper():
                current += 1
                deepest = max(deepest, current)
        if hasattr(token, "tokens"):
            for child in token.tokens:
                deepest = max(deepest, depth(child, current))
        return deepest

    max_depth = 0
    for statement in sqlparse.parse(sql):
        max_depth = max(max_depth, depth(statement, 0))
    return max_depth


def _has_limit_clause(sql: str) -> bool:
    return bool(re.search(r"\bLIMIT\s+\d+\b", sql, re.IGNORECASE))


def _is_aggregate_or_single_result(sql: str) -> bool:
    upper = sql.upper()
    return any(fn in upper for fn in ("COUNT(", "SUM(", "AVG(", "MIN(", "MAX("))


def _estimate_rows_scanned(sql: str, db_path: str) -> int | None:
    """Best-effort EXPLAIN row estimate. Returns None if it can't be determined
    (a guardrail should fail closed on KNOWN danger, not on its own tooling breaking)."""
    from app.db import ro_connect

    try:
        con = ro_connect(db_path)
        try:
            rows = con.execute(f"EXPLAIN {sql}").fetchall()
        finally:
            con.close()
        plan_text = "\n".join(str(r) for r in rows)
        matches = re.findall(
            r"(?:EC|Estimated Cardinality|rows=|~)\s*(\d+)\s*(?:rows)?", plan_text, re.IGNORECASE
        )
        if matches:
            return max(int(m) for m in matches)
    except Exception as e:
        logger.warning(f"Could not estimate scanned rows via EXPLAIN: {e}")
    return None


def apply_guardrails(sql: str, config: GuardrailConfig | None = None, db_path: str | None = None) -> GuardrailResult:
    config = config or GuardrailConfig()
    blocked_reasons: list[str] = []
    warnings: list[str] = []
    rewritten_sql = sql.strip().rstrip(";")

    # 1. Keyword blocklist
    bad_keyword = _contains_blocked_keyword(rewritten_sql, config.blocked_keywords)
    if bad_keyword and (config.block_ddl or config.block_dml_writes):
        blocked_reasons.append(f"Query contains blocked keyword '{bad_keyword}'.")
        logger.warning(f"BLOCKED query (keyword={bad_keyword}): {sql}")

    # 1b. File/network-reading table functions (not covered by the keyword list)
    fn_pattern = r"\b(" + "|".join(config.blocked_functions) + r")\s*\("
    fn_match = re.search(fn_pattern, rewritten_sql, re.IGNORECASE)
    if fn_match:
        blocked_reasons.append(f"Query calls blocked function '{fn_match.group(1).lower()}()'.")
        logger.warning(f"BLOCKED query (function={fn_match.group(1)}): {sql}")

    # 2. Subquery depth
    depth = _max_subquery_depth(rewritten_sql)
    if depth > config.max_subquery_depth:
        blocked_reasons.append(
            f"Subquery nesting depth {depth} exceeds max allowed {config.max_subquery_depth}."
        )
        logger.warning(f"BLOCKED query (subquery depth={depth}): {sql}")

    # 3. Row limit enforcement — inject rather than block
    if not _has_limit_clause(rewritten_sql):
        if _is_aggregate_or_single_result(rewritten_sql):
            warnings.append("No LIMIT clause, but query looks aggregate — left as-is.")
        else:
            rewritten_sql = f"{rewritten_sql} LIMIT {config.default_row_limit}"
            warnings.append(f"No LIMIT clause found — injected LIMIT {config.default_row_limit}.")

    # 4. EXPLAIN-based scan size estimate
    if not blocked_reasons and config.max_estimated_rows_scanned is not None:
        if db_path is None:
            warnings.append("No database path provided — skipped EXPLAIN-based scan-size check.")
        else:
            estimated = _estimate_rows_scanned(rewritten_sql, db_path)
            if estimated is None:
                warnings.append("Could not estimate scanned rows from EXPLAIN output — check skipped.")
            elif estimated > config.max_estimated_rows_scanned:
                blocked_reasons.append(
                    f"Estimated rows scanned ({estimated:,}) exceeds max allowed "
                    f"({config.max_estimated_rows_scanned:,})."
                )
                logger.warning(f"BLOCKED query (estimated scan={estimated}): {sql}")

    allowed = len(blocked_reasons) == 0
    if allowed:
        logger.info(f"ALLOWED query: {rewritten_sql}")

    return GuardrailResult(
        allowed=allowed, sql=rewritten_sql + ";",
        blocked_reasons=blocked_reasons, warnings=warnings,
    )
