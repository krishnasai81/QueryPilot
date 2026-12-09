"""
demo_all.py — one-command tour of the whole system (works offline with the mock backend,
uses real Groq automatically if GROQ_API_KEY is set).

    python demo_all.py
"""
import json

import app  # noqa: F401  (loads .env)
from app.db import ensure_database
from app.guardrails import apply_guardrails
from app.llm_client import pick_backend
from app.pipeline import ask_question
from app.schema_extractor import extract_schema


def banner(t):
    print("\n" + "#" * 88 + f"\n# {t}\n" + "#" * 88)


def show(r):
    print(f"status: {r.status}")
    if r.sql:
        print(f"sql: {r.sql}")
    if r.confidence is not None:
        print(f"confidence: {r.confidence:.2f}")
    for f in r.hallucination_flags:
        print(f"  ⚠ {f}")
    for e in r.errors:
        print(f"  ✖ {e}")
    if r.results:
        for row in r.results[:3]:
            print("  ", row)


ensure_database()
schema = extract_schema()
print(f"LLM backend: {pick_backend()}")

banner("1. Normal question -> generation -> guardrails -> sandbox -> confidence")
show(ask_question("What are the top 5 products by units sold?", schema=schema))

banner("2. Cross-validation: two structurally different SQL approaches must agree")
r = ask_question("Which country has the most active customers?", schema=schema, run_multi_query_validation=True)
show(r)
for s in (r.confidence_breakdown or {}).get("signals", []):
    print(f"   {s['name']:22s} {s['score']:.2f} (w={s['weight']})")

banner("3. Ambiguity -> asks for clarification instead of guessing")
r = ask_question("What is our total revenue?", schema=schema)
print("status:", r.status)
for i in (r.clarification or {}).get("interpretations", []):
    print("  -", i["label"])

banner("4. Guardrails block destructive / data-exfiltrating SQL")
for sql in ["DELETE FROM orders", "SELECT 1; DROP TABLE customers;", "SELECT * FROM read_csv('/etc/passwd')",
            "ALTER TABLE customers ADD COLUMN x INT"]:
    res = apply_guardrails(sql)
    print(f"  allowed={res.allowed}  {res.blocked_reasons}  <- {sql}")

banner("5. Hallucination detection: confidently-wrong SQL gets caught")
import app.llm_client as llm

orig = llm._call_mock


def wrong(prompt):
    out = orig(prompt)
    out.sql, out.tables_used, out.confidence = "SELECT COUNT(*) AS n FROM customers;", ["customers"], 0.95
    return out


llm._call_mock = wrong
r = ask_question("What are the top 5 products by units sold?", schema=schema, llm_backend="mock")
llm._call_mock = orig
show(r)
