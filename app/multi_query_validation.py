"""
multi_query_validation.py
---------------------------
Phase 3, Step 3: Generate two structurally different SQL approaches, execute both,
and check agreement. Agreement between independent derivations = strong signal.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from app.guardrails import GuardrailConfig
from app.llm_client import GeneratedSQL, generate_sql
from app.prompt_constructor import PromptResult, build_prompt
from app.sandbox_executor import ExecutionResult, execute_query
from app.schema_extractor import DatabaseSchema

ALTERNATE_APPROACH_INSTRUCTION = (
    "\nIMPORTANT: Use a DIFFERENT query structure than the most obvious one — "
    "e.g. a correlated subquery or CTE instead of a JOIN, or a different "
    "aggregation order — while still correctly answering the question. This "
    "is being used for independent cross-validation, so it must not be "
    "structurally identical to the simplest approach."
)


@dataclass
class MultiQueryResult:
    sql_a: str
    sql_b: str
    agree: bool
    comparison_detail: str
    df_a: pd.DataFrame | None = None
    df_b: pd.DataFrame | None = None
    errors: list[str] = field(default_factory=list)


def _results_match(df_a: pd.DataFrame, df_b: pd.DataFrame, numeric_tolerance: float = 1e-6) -> tuple[bool, str]:
    if df_a.shape != df_b.shape:
        return False, f"Shape mismatch: {df_a.shape} vs {df_b.shape}."

    try:
        sorted_a = df_a.sort_values(by=list(df_a.columns)).reset_index(drop=True)
        sorted_b = df_b.sort_values(by=list(df_b.columns)).reset_index(drop=True)
    except Exception:
        sorted_a, sorted_b = df_a.reset_index(drop=True), df_b.reset_index(drop=True)

    if list(sorted_a.columns) != list(sorted_b.columns) and len(sorted_a.columns) == len(sorted_b.columns):
        sorted_b.columns = sorted_a.columns

    try:
        for col in sorted_a.columns:
            if pd.api.types.is_numeric_dtype(sorted_a[col]) and pd.api.types.is_numeric_dtype(sorted_b[col]):
                if not (sorted_a[col].sub(sorted_b[col]).abs() <= numeric_tolerance).all():
                    return False, f"Column '{col}' differs beyond tolerance."
            else:
                if not sorted_a[col].astype(str).equals(sorted_b[col].astype(str)):
                    return False, f"Column '{col}' differs."
    except Exception as e:
        return False, f"Comparison error (treated as disagreement): {e}"

    return True, "Results match after order-insensitive comparison."


def cross_validate(
    question: str,
    schema: DatabaseSchema,
    llm_backend: str | None = None,
    guardrail_config: GuardrailConfig | None = None,
) -> MultiQueryResult:
    prompt_result: PromptResult = build_prompt(question, schema=schema)
    if prompt_result.prompt is None:
        raise ValueError("cross_validate() called on an ambiguous question.")

    gen_a: GeneratedSQL = generate_sql(prompt_result.prompt, backend=llm_backend)
    gen_b: GeneratedSQL = generate_sql(prompt_result.prompt + ALTERNATE_APPROACH_INSTRUCTION, backend=llm_backend)

    exec_a: ExecutionResult = execute_query(gen_a.sql, guardrail_config=guardrail_config)
    exec_b: ExecutionResult = execute_query(gen_b.sql, guardrail_config=guardrail_config)

    errors = []
    if not exec_a.success:
        errors.extend([f"Approach A failed: {e}" for e in exec_a.errors])
    if not exec_b.success:
        errors.extend([f"Approach B failed: {e}" for e in exec_b.errors])

    if errors:
        return MultiQueryResult(
            sql_a=gen_a.sql, sql_b=gen_b.sql, agree=False,
            comparison_detail="Could not compare — at least one approach failed execution.",
            errors=errors,
        )

    agree, detail = _results_match(exec_a.dataframe, exec_b.dataframe)
    return MultiQueryResult(
        sql_a=exec_a.sql_executed, sql_b=exec_b.sql_executed,
        agree=agree, comparison_detail=detail, df_a=exec_a.dataframe, df_b=exec_b.dataframe,
    )
