"""
prompt_constructor.py
----------------------
Phase 1, Step 2: Build the dynamic prompt constructor.

Assembles, per question: the filtered schema, FK relationships, sample values /
business glossary, and few-shot examples. Checks ambiguity first — if flagged,
returns a clarification request instead of a prompt.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.ambiguity import ClarificationRequest, detect_ambiguity
from app.schema_extractor import DatabaseSchema, extract_schema
from app.schema_filter import filter_relevant_tables

SYSTEM_PREAMBLE = """You are a SQL generation assistant for a read-only analytics interface.
Given a database schema and a natural language question, write a single
SELECT query (DuckDB/Postgres-compatible SQL) that answers the question.

Rules:
- Only use tables and columns shown in the schema below. Never invent columns.
- Only generate SELECT statements. Never write INSERT, UPDATE, DELETE, DROP, ALTER, or any DDL/DML.
- Prefer explicit JOIN ... ON clauses over comma joins.
- If the question requires a business term explained in a column comment
  (e.g. how to compute revenue), follow that comment's guidance exactly.
- Always add a LIMIT if the question doesn't imply an aggregate/single result.
"""

FEW_SHOT_EXAMPLES = [
    {
        "question": "How many completed orders were placed in 2025?",
        "sql": (
            "SELECT COUNT(*) FROM orders "
            "WHERE status = 'completed' AND order_date BETWEEN '2025-01-01' AND '2025-12-31';"
        ),
    },
    {
        "question": "What are the top 5 products by units sold?",
        "sql": (
            "SELECT p.product_name, SUM(oi.quantity) AS units_sold "
            "FROM order_items oi JOIN products p ON oi.product_id = p.product_id "
            "GROUP BY p.product_name ORDER BY units_sold DESC LIMIT 5;"
        ),
    },
    {
        "question": "Which country has the most active customers?",
        "sql": (
            "SELECT country, COUNT(*) AS active_customers FROM customers "
            "WHERE is_active = true GROUP BY country ORDER BY active_customers DESC LIMIT 1;"
        ),
    },
    {
        "question": "Show net revenue by month for completed orders.",
        "sql": (
            "SELECT DATE_TRUNC('month', o.order_date) AS month, "
            "SUM(oi.unit_price_at_sale * oi.quantity) AS net_revenue "
            "FROM order_items oi "
            "JOIN orders o ON oi.order_id = o.order_id "
            "WHERE o.status = 'completed' "
            "GROUP BY month ORDER BY month;"
        ),
    },
]


@dataclass
class PromptResult:
    prompt: str | None
    clarification: ClarificationRequest | None
    tables_used: list[str]


def build_prompt(
    question: str,
    schema: DatabaseSchema | None = None,
    n_few_shot: int = 4,
    similarity_threshold: float = 0.05,
    dialect: str = "duckdb",
) -> PromptResult:
    clarification = detect_ambiguity(question)
    if clarification is not None:
        return PromptResult(prompt=None, clarification=clarification, tables_used=[])

    if schema is None:
        schema = extract_schema()

    relevance = filter_relevant_tables(question, schema, threshold=similarity_threshold)
    kept_tables = [r.table for r in relevance if r.included]

    schema_blocks = schema.as_text_blocks()
    schema_section = "\n\n".join(schema_blocks[t] for t in kept_tables)

    examples_section = "\n\n".join(
        f"Q: {ex['question']}\nSQL: {ex['sql']}" for ex in FEW_SHOT_EXAMPLES[:n_few_shot]
    )

    dialect_rule = f"Generate SQL compatible with the {dialect} SQL dialect. Avoid functions unsupported by that dialect."
    if dialect == "mysql":
        dialect_rule += " For monthly date grouping, prefer DATE_FORMAT(date_column, '%Y-%m') instead of DATE_TRUNC."
    elif dialect == "postgresql":
        dialect_rule += " PostgreSQL supports DATE_TRUNC for date grouping."
    prompt = f"""{SYSTEM_PREAMBLE}
{dialect_rule}
### Relevant schema
{schema_section}

### Examples
{examples_section}

### Question
{question}

### Response format
Return JSON with keys: sql, explanation, confidence (0-1), tables_used.
"""
    return PromptResult(prompt=prompt, clarification=None, tables_used=kept_tables)
