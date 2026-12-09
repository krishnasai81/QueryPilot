"""
ambiguity.py
------------
Phase 1, Step 4: Handle ambiguity explicitly.

When a question uses a term that maps to more than one plausible column or
calculation in this schema (e.g. "revenue" could mean gross line-item total
or net of cancelled orders), we don't let the LLM silently guess. This module
flags likely ambiguity and builds a structured ClarificationRequest with one
example SQL fragment per interpretation.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Interpretation:
    label: str
    explanation: str
    example_sql: str


@dataclass
class ClarificationRequest:
    term: str
    matched_phrase: str
    interpretations: list[Interpretation]

    def to_dict(self) -> dict:
        return {
            "type": "clarification_needed",
            "ambiguous_term": self.term,
            "matched_phrase": self.matched_phrase,
            "interpretations": [
                {"label": i.label, "explanation": i.explanation, "example_sql": i.example_sql}
                for i in self.interpretations
            ],
        }


AMBIGUITY_RULES: dict[str, dict] = {
    "revenue": {
        "phrases": ["revenue", "sales total", "total sales", "income"],
        "interpretations": [
            Interpretation(
                label="Gross revenue (all orders)",
                explanation="Sum of order_items.unit_price_at_sale * quantity across every order, "
                            "regardless of status.",
                example_sql="SELECT SUM(oi.unit_price_at_sale * oi.quantity) FROM order_items oi;",
            ),
            Interpretation(
                label="Net revenue (completed orders only)",
                explanation="Same sum, but joined to orders and filtered to status = 'completed', "
                            "excluding cancelled/refunded/pending orders.",
                example_sql=(
                    "SELECT SUM(oi.unit_price_at_sale * oi.quantity) "
                    "FROM order_items oi JOIN orders o ON oi.order_id = o.order_id "
                    "WHERE o.status = 'completed';"
                ),
            ),
            Interpretation(
                label="Profit (revenue minus cost)",
                explanation="Uses products.cost_price against the sale price to compute margin, "
                            "rather than top-line revenue.",
                example_sql=(
                    "SELECT SUM((oi.unit_price_at_sale - p.cost_price) * oi.quantity) "
                    "FROM order_items oi JOIN products p ON oi.product_id = p.product_id;"
                ),
            ),
        ],
    },
    "customers": {
        "phrases": ["how many customers", "number of customers", "customer count", "all customers"],
        "interpretations": [
            Interpretation(
                label="All customer accounts",
                explanation="Every row in customers, active or not.",
                example_sql="SELECT COUNT(*) FROM customers;",
            ),
            Interpretation(
                label="Active customers only",
                explanation="Filtered to customers.is_active = true — likely what's meant by "
                            "'current' customers.",
                example_sql="SELECT COUNT(*) FROM customers WHERE is_active = true;",
            ),
        ],
    },
    "orders": {
        "phrases": ["how many orders", "number of orders", "order count"],
        "interpretations": [
            Interpretation(
                label="All orders",
                explanation="Every row in orders regardless of status.",
                example_sql="SELECT COUNT(*) FROM orders;",
            ),
            Interpretation(
                label="Completed orders only",
                explanation="Excludes cancelled, refunded, and pending orders.",
                example_sql="SELECT COUNT(*) FROM orders WHERE status = 'completed';",
            ),
        ],
    },
}


def detect_ambiguity(question: str) -> ClarificationRequest | None:
    """Scan the question for a known-ambiguous term. Returns the first match."""
    q_lower = question.lower()
    for term, rule in AMBIGUITY_RULES.items():
        for phrase in rule["phrases"]:
            if phrase in q_lower:
                return ClarificationRequest(
                    term=term, matched_phrase=phrase, interpretations=rule["interpretations"]
                )
    return None
