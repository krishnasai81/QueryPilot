"""
llm_client.py
--------------
Phase 2, Step 1: Generate SQL with structured output via forced tool calling.

Backends:
  - "groq": FREE tier (no credit card) — Llama 3.3 70B via Groq's OpenAI-compatible API.
            Needs GROQ_API_KEY. Get one at https://console.groq.com
  - "anthropic": Claude via Messages API tool use (paid). Needs ANTHROPIC_API_KEY.
  - "mock": deterministic offline generator so the project runs with no key at all.

Auto-selection when backend=None: anthropic -> groq -> mock (by which key is set).
Everything downstream only sees a GeneratedSQL object.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

GENERATE_SQL_TOOL = {
    "name": "generate_sql",
    "description": "Return the SQL query that answers the user's question, plus metadata.",
    "input_schema": {
        "type": "object",
        "properties": {
            "sql": {"type": "string",
                    "description": "A single read-only SELECT statement that answers the question."},
            "explanation": {"type": "string",
                            "description": "Plain-language explanation of what the query does."},
            "confidence": {"type": "number",
                           "description": "Self-reported confidence (0-1) the SQL answers the question."},
            "tables_used": {"type": "array", "items": {"type": "string"},
                            "description": "Names of every table referenced in the SQL."},
        },
        "required": ["sql", "explanation", "confidence", "tables_used"],
    },
}

DEFAULT_MODEL = "claude-sonnet-4-6"
DEFAULT_GROQ_MODEL = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")


@dataclass
class GeneratedSQL:
    sql: str
    explanation: str
    confidence: float
    tables_used: list[str] = field(default_factory=list)
    raw_backend: str = "unknown"


def _call_anthropic(prompt: str, model: str) -> GeneratedSQL:
    import anthropic

    client = anthropic.Anthropic()
    response = client.messages.create(
        model=model,
        max_tokens=1024,
        tools=[GENERATE_SQL_TOOL],
        tool_choice={"type": "tool", "name": "generate_sql"},
        messages=[{"role": "user", "content": prompt}],
    )
    for block in response.content:
        if block.type == "tool_use" and block.name == "generate_sql":
            data = block.input
            return GeneratedSQL(
                sql=data["sql"], explanation=data["explanation"],
                confidence=float(data["confidence"]),
                tables_used=data.get("tables_used", []), raw_backend="anthropic",
            )
    raise RuntimeError("Model did not return a generate_sql tool call")




def _call_groq(prompt: str, model: str) -> GeneratedSQL:
    from openai import OpenAI

    client = OpenAI(
        api_key=os.environ["GROQ_API_KEY"],
        base_url="https://api.groq.com/openai/v1",
    )

    response = client.chat.completions.create(
        model=model,
        max_completion_tokens=1024,
        temperature=0.1,
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "generate_sql",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {
                        "sql": {"type": "string"},
                        "explanation": {"type": "string"},
                        "confidence": {"type": "number"},
                        "tables_used": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
                    "required": [
                        "sql",
                        "explanation",
                        "confidence",
                        "tables_used",
                    ],
                    "additionalProperties": False,
                },
            },
        },
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a SQL generation assistant for a read-only "
                    "analytics application. Generate exactly one SELECT "
                    "statement using only the supplied database schema. "
                    "Never generate INSERT, UPDATE, DELETE, DROP, ALTER, "
                    "TRUNCATE, or other data-modifying statements. "
                    "Return the fields required by the JSON schema. "
                    "Confidence must be between 0 and 1. "
                    "List every table referenced in the SQL."
                ),
            },
            {"role": "user", "content": prompt},
        ],
    )

    content = response.choices[0].message.content

    if not content:
        raise RuntimeError("Groq returned an empty response")

    try:
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Groq returned invalid JSON: {content}"
        ) from exc

    required = {"sql", "explanation", "confidence", "tables_used"}
    missing = required - data.keys()

    if missing:
        raise RuntimeError(
            f"Groq response is missing fields: {sorted(missing)}"
        )

    if not isinstance(data["sql"], str):
        raise RuntimeError("Groq returned an invalid SQL field")

    if not isinstance(data["explanation"], str):
        raise RuntimeError("Groq returned an invalid explanation")

    if not isinstance(data["tables_used"], list):
        raise RuntimeError("Groq returned invalid tables_used")

    confidence = float(data["confidence"])

    if not 0 <= confidence <= 1:
        raise RuntimeError("Confidence must be between 0 and 1")

    return GeneratedSQL(
        sql=data["sql"],
        explanation=data["explanation"],
        confidence=confidence,
        tables_used=data["tables_used"],
        raw_backend="groq",
    )


# ---------------------------------------------------------------------------
# Mock backend (no API key needed). Pattern-matches a few known question shapes.
# `alt_sql` is a structurally different but equivalent query, used for
# multi-query cross-validation.
# ---------------------------------------------------------------------------
_MOCK_RULES: list[tuple[re.Pattern, dict]] = [
    (
        re.compile(r"top (\d+) products.*units sold", re.I),
        {
            "sql": "SELECT p.product_name, SUM(oi.quantity) AS units_sold "
                   "FROM order_items oi JOIN products p ON oi.product_id = p.product_id "
                   "GROUP BY p.product_name ORDER BY units_sold DESC LIMIT {n};",
            "alt_sql": "SELECT p.product_name, "
                       "(SELECT COALESCE(SUM(oi2.quantity), 0) FROM order_items oi2 "
                       " WHERE oi2.product_id = p.product_id) AS units_sold "
                       "FROM products p ORDER BY units_sold DESC LIMIT {n};",
            "explanation": "Joins order_items to products and sums quantity per product, "
                           "returning the top N by units sold.",
            "confidence": 0.9,
            "tables_used": ["order_items", "products"],
        },
    ),
    (
        re.compile(r"country.*most active customers", re.I),
        {
            "sql": "SELECT country, COUNT(*) AS active_customers FROM customers "
                   "WHERE is_active = true GROUP BY country ORDER BY active_customers DESC LIMIT 1;",
            "alt_sql": "WITH per_country AS ("
                       "SELECT country, COUNT(*) AS active_customers FROM customers "
                       "WHERE is_active = true GROUP BY country) "
                       "SELECT country, active_customers FROM per_country "
                       "ORDER BY active_customers DESC LIMIT 1;",
            "explanation": "Counts active customers grouped by country and returns the top country.",
            "confidence": 0.88,
            "tables_used": ["customers"],
        },
    ),
    (
        re.compile(r"electronics", re.I),
        {
            "sql": "SELECT product_id, product_name, unit_price FROM products "
                   "WHERE category = 'Electronics' LIMIT 1000;",
            "alt_sql": "SELECT product_id, product_name, unit_price FROM products "
                       "WHERE category IN (SELECT DISTINCT category FROM products "
                       "WHERE category = 'Electronics') LIMIT 1000;",
            "explanation": "Filters products to the Electronics category.",
            "confidence": 0.85,
            "tables_used": ["products"],
        },
    ),
]

_MOCK_FALLBACK = {
    "sql": "SELECT * FROM customers LIMIT 1000;",
    "explanation": "Fallback: question didn't match a known pattern in mock mode. "
                   "Set GROQ_API_KEY (free) for real generation.",
    "confidence": 0.2,
    "tables_used": ["customers"],
}


def _call_mock(prompt: str) -> GeneratedSQL:
    match = re.search(r"### Question\n(.+?)\n\n### Response format", prompt, re.S)
    question = match.group(1).strip() if match else prompt
    want_alternate = "IMPORTANT: Use a DIFFERENT query structure" in prompt

    for pattern, template in _MOCK_RULES:
        m = pattern.search(question)
        if m:
            sql_key = "alt_sql" if (want_alternate and "alt_sql" in template) else "sql"
            sql = template[sql_key]
            if "{n}" in sql:
                n = m.group(1) if m.groups() else "5"
                sql = sql.format(n=n)
            return GeneratedSQL(
                sql=sql, explanation=template["explanation"],
                confidence=template["confidence"],
                tables_used=template["tables_used"], raw_backend="mock",
            )
    return GeneratedSQL(**_MOCK_FALLBACK, raw_backend="mock")


def pick_backend() -> str:
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("GROQ_API_KEY"):
        return "groq"
    return "mock"


def generate_sql(prompt: str, backend: str | None = None, model: str | None = None) -> GeneratedSQL:
    backend = backend or pick_backend()
    if backend == "anthropic":
        return _call_anthropic(prompt, model or DEFAULT_MODEL)
    if backend == "groq":
        return _call_groq(prompt, model or DEFAULT_GROQ_MODEL)
    if backend == "mock":
        return _call_mock(prompt)
    raise ValueError(f"Unknown backend: {backend}")
