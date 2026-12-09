"""
result_sanity.py
------------------
Phase 3, Step 2: Result sanity checking, derived from the live database
(real row counts / date ranges), not hardcoded guesses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd
from app.db import ro_connect
from app.schema_extractor import DB_PATH


@dataclass
class SanityCheck:
    name: str
    passed: bool
    detail: str


@dataclass
class SanityReport:
    checks: list[SanityCheck] = field(default_factory=list)

    @property
    def pass_rate(self) -> float:
        if not self.checks:
            return 1.0
        return sum(c.passed for c in self.checks) / len(self.checks)

    @property
    def failures(self) -> list[SanityCheck]:
        return [c for c in self.checks if not c.passed]


def _table_row_counts(db_path: str) -> dict[str, int]:
    con = ro_connect(db_path)
    try:
        names = [t for (t,) in con.execute(
            "SELECT table_name FROM duckdb_tables() WHERE schema_name = 'main'").fetchall()]
        return {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in names}
    finally:
        con.close()


def _known_date_range(db_path: str, date_columns: list[tuple[str, str]]) -> tuple | None:
    if not date_columns:
        return None
    mins, maxs = [], []
    con = ro_connect(db_path)
    try:
        for table, col in date_columns:
            try:
                row = con.execute(f'SELECT MIN("{col}"), MAX("{col}") FROM "{table}"').fetchone()
                if row and row[0] is not None:
                    mins.append(row[0])
                    maxs.append(row[1])
            except Exception:
                continue
    finally:
        con.close()
    if not mins:
        return None
    return min(mins), max(maxs)


def check_result_sanity(
    df: pd.DataFrame,
    sql: str,
    db_path: str = DB_PATH,
    date_columns: list[tuple[str, str]] | None = None,
    null_heavy_threshold: float = 0.5,
) -> SanityReport:
    if date_columns is None:
        date_columns = [("customers", "signup_date"), ("orders", "order_date")]

    checks: list[SanityCheck] = []
    upper_sql = sql.upper()

    if df.empty:
        checks.append(SanityCheck("non_empty_result", False, "Query returned zero rows."))
        return SanityReport(checks=checks)
    checks.append(SanityCheck("non_empty_result", True, f"Returned {len(df)} row(s)."))

    numeric_cols = df.select_dtypes(include="number").columns
    if "COUNT(" in upper_sql or "SUM(" in upper_sql:
        for col in numeric_cols:
            col_min = df[col].min()
            if col_min is not None and col_min < 0:
                checks.append(SanityCheck(
                    f"non_negative:{col}", False,
                    f"Column '{col}' has a negative value ({col_min}) in an aggregate query."))
            else:
                checks.append(SanityCheck(f"non_negative:{col}", True, f"'{col}' has no negative values."))

    if "COUNT(" in upper_sql:
        table_counts = _table_row_counts(db_path)
        max_possible = max(table_counts.values()) if table_counts else None
        for col in numeric_cols:
            col_max = df[col].max()
            if max_possible is not None and col_max is not None and col_max > max_possible:
                checks.append(SanityCheck(
                    f"count_magnitude:{col}", False,
                    f"COUNT result {col_max} in '{col}' exceeds the largest table's row count "
                    f"({max_possible}) — likely a fan-out from a bad JOIN."))
            else:
                checks.append(SanityCheck(f"count_magnitude:{col}", True,
                                           f"'{col}' magnitude is within expected bounds."))

    known_range = _known_date_range(db_path, date_columns)
    if known_range:
        db_min, db_max = known_range
        date_cols = [c for c in df.columns if pd.api.types.is_datetime64_any_dtype(df[c])]
        date_like_pattern = re.compile(r"^\d{4}-\d{2}-\d{2}")
        for c in df.columns:
            if c in date_cols or pd.api.types.is_numeric_dtype(df[c]):
                continue
            sample = df[c].dropna().astype(str)
            if sample.empty or not sample.head(5).str.match(date_like_pattern).all():
                continue
            try:
                parsed = pd.to_datetime(df[c], errors="raise", format="ISO8601")
                if parsed.notna().all():
                    date_cols.append(c)
            except Exception:
                continue
        for col in date_cols:
            col_values = pd.to_datetime(df[col])
            out_of_range = (col_values < pd.Timestamp(db_min)) | (col_values > pd.Timestamp(db_max))
            if out_of_range.any():
                checks.append(SanityCheck(
                    f"date_range:{col}", False,
                    f"Column '{col}' has {out_of_range.sum()} value(s) outside the data's known "
                    f"range ({db_min} to {db_max})."))
            else:
                checks.append(SanityCheck(f"date_range:{col}", True,
                                           f"'{col}' values are within the known data range."))

    for col in df.columns:
        null_frac = df[col].isna().mean()
        if null_frac >= null_heavy_threshold:
            checks.append(SanityCheck(
                f"null_heavy:{col}", False,
                f"Column '{col}' is {null_frac:.0%} NULL — check for a mismatched JOIN condition."))

    return SanityReport(checks=checks)
