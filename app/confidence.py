"""
confidence.py
--------------
Phase 3, Step 4: Combine all signals into one 0-1 confidence score, always
returned with a per-signal breakdown.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ConfidenceSignal:
    name: str
    score: float
    weight: float
    detail: str


@dataclass
class ConfidenceBreakdown:
    signals: list[ConfidenceSignal] = field(default_factory=list)

    @property
    def overall(self) -> float:
        total_weight = sum(s.weight for s in self.signals)
        if total_weight == 0:
            return 0.0
        return sum(s.score * s.weight for s in self.signals) / total_weight

    def as_dict(self) -> dict:
        return {
            "overall": round(self.overall, 3),
            "signals": [
                {"name": s.name, "score": round(s.score, 3), "weight": s.weight, "detail": s.detail}
                for s in self.signals
            ],
        }


DEFAULT_WEIGHTS = {
    "syntax_valid": 1.0,
    "back_translation": 2.0,
    "result_sanity": 2.0,
    "multi_query_agreement": 2.5,
    "schema_coverage": 1.0,
}


def compute_schema_coverage(tables_used: list[str], expected_tables: list[str]) -> float:
    """Precision-oriented: did the query stick to tables it was actually shown?
    (Not penalizing a correct minimal query for ignoring FK-neighbor tables.)"""
    if not expected_tables:
        return 1.0
    used = set(t.lower() for t in tables_used)
    expected = set(t.lower() for t in expected_tables)
    if not used:
        return 0.0
    return len(used & expected) / len(used)


def build_confidence_breakdown(
    *,
    execution_succeeded: bool,
    llm_self_reported_confidence: float | None = None,
    back_translation_score: float | None = None,
    sanity_pass_rate: float | None = None,
    multi_query_agree: bool | None = None,
    schema_coverage_score: float | None = None,
    weights: dict[str, float] | None = None,
) -> ConfidenceBreakdown:
    weights = weights or DEFAULT_WEIGHTS
    signals: list[ConfidenceSignal] = []

    signals.append(ConfidenceSignal(
        "syntax_valid", 1.0 if execution_succeeded else 0.0, weights["syntax_valid"],
        "Query passed syntax validation and executed successfully." if execution_succeeded
        else "Query failed syntax validation or execution."))

    if llm_self_reported_confidence is not None:
        signals.append(ConfidenceSignal(
            "llm_self_reported", llm_self_reported_confidence, weights.get("llm_self_reported", 0.5),
            f"Model reported {llm_self_reported_confidence:.2f} confidence (weighted low — weakest signal)."))

    if back_translation_score is not None:
        signals.append(ConfidenceSignal(
            "back_translation", back_translation_score, weights["back_translation"],
            f"SQL-to-question back-translation alignment: {back_translation_score:.3f}."))

    if sanity_pass_rate is not None:
        signals.append(ConfidenceSignal(
            "result_sanity", sanity_pass_rate, weights["result_sanity"],
            f"{sanity_pass_rate:.0%} of result sanity checks passed."))

    if multi_query_agree is not None:
        signals.append(ConfidenceSignal(
            "multi_query_agreement", 1.0 if multi_query_agree else 0.0, weights["multi_query_agreement"],
            "Two independently-generated queries agreed on the result." if multi_query_agree
            else "Two independently-generated queries produced DIFFERENT results — treat with caution."))

    if schema_coverage_score is not None:
        signals.append(ConfidenceSignal(
            "schema_coverage", schema_coverage_score, weights["schema_coverage"],
            f"Schema coverage: {schema_coverage_score:.2f} (tables used vs. tables offered)."))

    return ConfidenceBreakdown(signals=signals)
