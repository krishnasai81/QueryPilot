"""
pipeline.py
------------
Ties Phase 1 (prompting), Phase 2 (generation, safety, execution) and Phase 3
(hallucination detection) into one function: ask_question().

Robustness notes (these fixed real 500 errors):
  - Results are converted via DataFrame.to_json so NaN/NaT/numpy types become
    valid JSON (Starlette's JSONResponse rejects NaN with allow_nan=False).
  - LLM/API failures (rate limit, bad tool call, no network) are caught and
    returned as a structured error instead of crashing the request.
  - A failing back-translation call degrades gracefully (signal skipped).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from app.back_translation import verify_sql_matches_question
from app.confidence import build_confidence_breakdown, compute_schema_coverage
from app.guardrails import GuardrailConfig
from app.llm_client import GeneratedSQL, generate_sql
from app.multi_query_validation import cross_validate
from app.prompt_constructor import build_prompt
from app.result_sanity import check_result_sanity
from app.sandbox_executor import ExecutionResult, execute_query
from app.schema_extractor import DatabaseSchema, extract_schema
from sqlalchemy.engine import Engine


@dataclass
class QueryResponse:
    status: str  # "ok" | "clarification_needed" | "blocked" | "error"
    question: str
    sql: str | None = None
    explanation: str | None = None
    results: list[dict[str, Any]] | None = None
    row_count: int | None = None
    execution_time_ms: float | None = None
    clarification: dict | None = None
    confidence: float | None = None
    confidence_breakdown: dict | None = None
    hallucination_flags: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def df_to_records(df) -> list[dict[str, Any]]:
    """JSON-safe records: NaN/NaT -> null, dates -> ISO strings, numpy -> python."""
    return json.loads(df.to_json(orient="records", date_format="iso"))


def ask_question(
    question: str,
    schema: DatabaseSchema | None = None,
    llm_backend: str | None = None,
    guardrail_config: GuardrailConfig | None = None,
    run_multi_query_validation: bool = False,
    engine: Engine | None = None,
    dialect: str = "duckdb",
) -> QueryResponse:
    if schema is None:
        schema = extract_schema()

    prompt_result = build_prompt(question, schema=schema, dialect=dialect)

    if prompt_result.clarification is not None:
        return QueryResponse(
            status="clarification_needed", question=question,
            clarification=prompt_result.clarification.to_dict(),
        )

    # Phase 2: generation (LLM failures become a structured error, not a 500)
    try:
        generated: GeneratedSQL = generate_sql(prompt_result.prompt, backend=llm_backend)
    except Exception as e:
        return QueryResponse(
            status="error", question=question,
            errors=[f"LLM call failed: {type(e).__name__}: {e}"],
        )

    # Reject empty or whitespace-only SQL before it reaches the executor.
    if not generated.sql or not generated.sql.strip():
        return QueryResponse(
            status="blocked",
            question=question,
            explanation="QueryPilot only supports read-only SELECT queries.",
            errors=[
                "No SQL was generated. The request may be outside the supported query operations."
            ],
        )

    # Execute only after confirming that SQL was generated.
    exec_result: ExecutionResult = execute_query(
        generated.sql,
        guardrail_config=guardrail_config,
        engine=engine,
    )

    if not exec_result.success:
        is_guardrail_block = any(
            "blocked keyword" in e or "blocked function" in e or "exceeds max allowed" in e for e in exec_result.errors
        )
        return QueryResponse(
            status="blocked" if is_guardrail_block else "error",
            question=question, sql=exec_result.sql_executed or generated.sql,
            explanation=generated.explanation,
            errors=exec_result.errors, warnings=exec_result.warnings,
        )

    # Phase 3: hallucination detection
    hallucination_flags: list[str] = []
    warnings = list(exec_result.warnings)

    back_trans_score = None
    try:
        back_trans = verify_sql_matches_question(question, exec_result.sql_executed)
        back_trans_score = back_trans.alignment_score
        if back_trans.flagged:
            hallucination_flags.append(
                f"Back-translation diverged from the original question (alignment "
                f"{back_trans.alignment_score:.2f}): SQL appears to answer "
                f"'{back_trans.reconstructed_question}' instead."
            )
    except Exception as e:
        warnings.append(f"Back-translation check skipped: {type(e).__name__}: {e}")

    sanity = check_result_sanity(exec_result.dataframe, exec_result.sql_executed)
    for failure in sanity.failures:
        hallucination_flags.append(f"Result sanity check failed [{failure.name}]: {failure.detail}")

    schema_coverage = compute_schema_coverage(generated.tables_used, prompt_result.tables_used)
    if schema_coverage < 0.5:
        hallucination_flags.append(
            f"Low schema coverage ({schema_coverage:.2f}) — query's tables don't closely match "
            f"what was offered for this question."
        )

    multi_query_agree = None
    if run_multi_query_validation and engine is None:
        try:
            mq = cross_validate(question, schema=schema, llm_backend=llm_backend,
                                guardrail_config=guardrail_config)
            multi_query_agree = mq.agree
            if not mq.agree:
                hallucination_flags.append(
                    f"Multi-query cross-validation disagreement: {mq.comparison_detail} "
                    f"(approach A: {mq.sql_a} | approach B: {mq.sql_b})"
                )
        except Exception as e:
            warnings.append(f"Cross-validation skipped: {type(e).__name__}: {e}")
    elif run_multi_query_validation and engine is not None:
        warnings.append("Cross-validation is currently available for the built-in DuckDB demo only.")

    breakdown = build_confidence_breakdown(
        execution_succeeded=True,
        llm_self_reported_confidence=generated.confidence,
        back_translation_score=back_trans_score,
        sanity_pass_rate=sanity.pass_rate,
        multi_query_agree=multi_query_agree,
        schema_coverage_score=schema_coverage,
    )

    return QueryResponse(
        status="ok", question=question, sql=exec_result.sql_executed,
        explanation=generated.explanation,
        results=df_to_records(exec_result.dataframe),
        row_count=exec_result.row_count, execution_time_ms=exec_result.execution_time_ms,
        confidence=breakdown.overall, confidence_breakdown=breakdown.as_dict(),
        hallucination_flags=hallucination_flags, warnings=warnings,
    )
