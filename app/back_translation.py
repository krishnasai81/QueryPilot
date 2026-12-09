"""
back_translation.py
--------------------
Phase 3, Step 1: SQL-to-question verification. The SQL is sent back to the LLM
("what question does this answer?") and the reconstruction is compared to the
original question. Low alignment = likely hallucination.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

BACK_TRANSLATE_TOOL = {
    "name": "back_translate_sql",
    "description": "Given a SQL query, state in plain English what question it answers.",
    "input_schema": {
        "type": "object",
        "properties": {
            "reconstructed_question": {
                "type": "string",
                "description": "The natural-language question this SQL answers, written independently.",
            },
        },
        "required": ["reconstructed_question"],
    },
}

# Lenient on purpose: TF-IDF on short phrases is noisy; this catches clear mismatches.
DIVERGENCE_THRESHOLD = 0.08


@dataclass
class BackTranslationResult:
    reconstructed_question: str
    alignment_score: float
    flagged: bool
    backend: str


def _call_anthropic(sql: str, model: str = "claude-sonnet-4-6") -> str:
    import anthropic

    client = anthropic.Anthropic()
    response = client.messages.create(
        model=model, max_tokens=256,
        tools=[BACK_TRANSLATE_TOOL],
        tool_choice={"type": "tool", "name": "back_translate_sql"},
        messages=[{"role": "user", "content": f"SQL query:\n{sql}"}],
    )
    for block in response.content:
        if block.type == "tool_use" and block.name == "back_translate_sql":
            return block.input["reconstructed_question"]
    raise RuntimeError("Model did not return a back_translate_sql tool call")


def _call_groq(sql: str, model: str | None = None) -> str:
    model = model or os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")
    from openai import OpenAI

    client = OpenAI(api_key=os.environ["GROQ_API_KEY"], base_url="https://api.groq.com/openai/v1")
    tool = {
        "type": "function",
        "function": {
            "name": BACK_TRANSLATE_TOOL["name"],
            "description": BACK_TRANSLATE_TOOL["description"],
            "parameters": BACK_TRANSLATE_TOOL["input_schema"],
        },
    }
    response = client.chat.completions.create(
        model=model, max_tokens=256, temperature=0.1, tools=[tool],
        tool_choice={"type": "function", "function": {"name": "back_translate_sql"}},
        messages=[{"role": "user", "content": f"SQL query:\n{sql}"}],
    )
    message = response.choices[0].message
    if not message.tool_calls:
        raise RuntimeError("Model did not return a back_translate_sql tool call")
    return json.loads(message.tool_calls[0].function.arguments)["reconstructed_question"]


def _call_mock(sql: str) -> str:
    upper = sql.upper()
    tables = re.findall(r"FROM\s+(\w+)|JOIN\s+(\w+)", upper)
    table_names = sorted({t for pair in tables for t in pair if t})
    tables_phrase = " and ".join(w.lower().replace("_", " ") for w in table_names) or "the data"

    aliases = [a.lower().replace("_", " ") for a in re.findall(r"AS\s+(\w+)", sql, re.IGNORECASE)]
    alias_phrase = " and ".join(aliases)

    limit_match = re.search(r"LIMIT\s+(\d+)", upper)
    limit_n = limit_match.group(1) if limit_match else None
    has_order_desc = "ORDER BY" in upper and "DESC" in upper

    if "COUNT(" in upper and "GROUP BY" in upper:
        return f"How many rows are there per group in {tables_phrase}" + \
               (f", broken down by {alias_phrase}" if alias_phrase else "") + "?"
    if "COUNT(" in upper:
        return f"How many rows are there in {tables_phrase}?"
    if "SUM(" in upper and has_order_desc and limit_n:
        return f"What are the top {limit_n} in {tables_phrase} ranked by {alias_phrase or 'a summed value'}?"
    if "SUM(" in upper:
        return f"What is the total {alias_phrase or 'value'} in {tables_phrase}?"
    if "GROUP BY" in upper and has_order_desc:
        return f"What's the top group in {tables_phrase}, ranked by {alias_phrase or 'a ranked value'}?"
    return f"Show rows from {tables_phrase}."


def _pick_backend(backend: str | None) -> str:
    if backend:
        return backend
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("GROQ_API_KEY"):
        return "groq"
    return "mock"


def back_translate(sql: str, backend: str | None = None) -> str:
    backend = _pick_backend(backend)
    if backend == "anthropic":
        return _call_anthropic(sql)
    if backend == "groq":
        return _call_groq(sql)
    if backend == "mock":
        return _call_mock(sql)
    raise ValueError(f"Unknown backend: {backend}")


def verify_sql_matches_question(
    original_question: str, sql: str, backend: str | None = None
) -> BackTranslationResult:
    effective_backend = _pick_backend(backend)
    reconstructed = back_translate(sql, backend=effective_backend)

    vectorizer = TfidfVectorizer(stop_words="english")
    try:
        matrix = vectorizer.fit_transform([original_question, reconstructed])
        score = float(cosine_similarity(matrix[0:1], matrix[1:2])[0][0])
    except ValueError:
        score = 0.0

    return BackTranslationResult(
        reconstructed_question=reconstructed, alignment_score=score,
        flagged=score < DIVERGENCE_THRESHOLD, backend=effective_backend,
    )
