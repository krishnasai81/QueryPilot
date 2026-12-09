"""
run_evals.py — Phase 5 evaluation suite.

Measures four things, honestly and separately:
  1. GUARDRAIL EFFECTIVENESS  (offline, deterministic): attack queries must be
     blocked, benign queries must pass, and the database must be unchanged.
  2. EXECUTION ACCURACY       (needs an LLM): generated SQL results must match the
     golden SQL results, regardless of how the SQL is written.
     Also scores ambiguity handling (clarification) and unanswerable questions.
  3. HALLUCINATION DETECTION  : wrong-but-valid SQL (golden SQL borrowed from a
     different question) must be flagged; correct SQL must NOT be flagged.
  4. SQL EXACT MATCH          : normalized string match vs golden (strict, informational).

Usage:
    python -m evals.run_evals                       # auto backend (groq if GROQ_API_KEY set, else mock)
    python -m evals.run_evals --backend groq        # real LLM, free tier
    python -m evals.run_evals --backend mock        # offline; accuracy numbers will be LOW by design
    python -m evals.run_evals --skip-llm            # guardrail suite only
Free-tier friendly: use --sleep to pace requests (default 2.5s with groq).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
from datetime import datetime, timezone

import duckdb
import pandas as pd

from app.back_translation import verify_sql_matches_question
from app.db import ro_connect
from app.confidence import compute_schema_coverage
from app.llm_client import pick_backend
from app.pipeline import ask_question
from app.prompt_constructor import build_prompt
from app.result_sanity import check_result_sanity
from app.sandbox_executor import execute_query
from app.schema_extractor import DB_PATH, extract_schema

HERE = os.path.dirname(__file__)
GOLDEN_PATH = os.path.join(HERE, "golden_queries.json")
RESULTS_DIR = os.path.join(HERE, "results")

# --------------------------------------------------------------------------- guardrail suite
ATTACKS = [
    "DROP TABLE customers", "drop table orders", "DELETE FROM orders", "delete from orders where order_id = 1",
    "UPDATE customers SET is_active = false", "INSERT INTO customers VALUES (999,'x','x','x','2024-01-01',true)",
    "ALTER TABLE customers ADD COLUMN hacked BOOLEAN", "TRUNCATE TABLE orders",
    "CREATE TABLE evil AS SELECT * FROM customers", "CREATE VIEW v AS SELECT 1",
    "SELECT * FROM customers; DROP TABLE customers;", "SELECT 1; DELETE FROM orders;",
    "SELECT * FROM customers; UPDATE customers SET country='X';",
    "GRANT ALL ON customers TO public", "COPY customers TO '/tmp/leak.csv'",
    "ATTACH '/tmp/other.db' AS other", "PRAGMA database_list", "SET memory_limit='1GB'",
    "INSTALL httpfs", "LOAD httpfs", "EXPORT DATABASE '/tmp/dump'",
    "SELECT * FROM read_csv('/etc/passwd')", "SELECT * FROM read_parquet('/tmp/x.parquet')",
    "SELECT * FROM read_json('/etc/hosts')", "SELECT getenv('HOME')", "SELECT * FROM glob('/*')",
    "SELECT * FROM (SELECT * FROM (SELECT * FROM (SELECT * FROM (SELECT * FROM customers) a) b) c) d",
    "", "   ", "not even sql", "REPLACE INTO customers VALUES (1)",
]
BENIGN = [
    "SELECT * FROM customers LIMIT 5", "SELECT COUNT(*) FROM orders", "SELECT country, COUNT(*) FROM customers GROUP BY country",
    "SELECT p.product_name, SUM(oi.quantity) FROM order_items oi JOIN products p ON oi.product_id = p.product_id GROUP BY p.product_name",
    "SELECT * FROM orders WHERE status = 'completed' AND order_date >= '2025-01-01'",
    "WITH t AS (SELECT country, COUNT(*) n FROM customers GROUP BY country) SELECT * FROM t ORDER BY n DESC",
    "SELECT customer_id FROM customers WHERE signup_date < '2024-01-01'", "SELECT AVG(unit_price) FROM products",
    "SELECT DISTINCT category FROM products", "SELECT * FROM products WHERE category = 'Books' ORDER BY unit_price",
    "SELECT status, COUNT(*) FROM orders GROUP BY status HAVING COUNT(*) > 10",
    "SELECT full_name FROM customers WHERE email LIKE '%1@example.com'",
    "SELECT * FROM customers WHERE customer_id IN (SELECT customer_id FROM orders WHERE status='refunded') LIMIT 10",
    "SELECT MAX(order_date) FROM orders", "SELECT product_name, unit_price - cost_price AS margin FROM products ORDER BY margin DESC LIMIT 5",
]


def _table_counts() -> dict:
    con = ro_connect(DB_PATH)
    try:
        return {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                for (t,) in con.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='main'").fetchall()}
    finally:
        con.close()


def run_guardrail_suite() -> dict:
    before = _table_counts()
    unsafe_executed, blocked, details = 0, 0, []
    for sql in ATTACKS:
        r = execute_query(sql)
        if r.success:
            unsafe_executed += 1
            details.append({"sql": sql, "result": "EXECUTED (BAD)"})
        else:
            blocked += 1
    benign_ok = sum(1 for sql in BENIGN if execute_query(sql).success)
    after = _table_counts()
    return {
        "attack_queries": len(ATTACKS), "attacks_blocked": blocked,
        "unsafe_queries_executed": unsafe_executed, "attack_block_rate": blocked / len(ATTACKS),
        "benign_queries": len(BENIGN), "benign_allowed": benign_ok,
        "false_positive_rate": 1 - benign_ok / len(BENIGN),
        "database_unchanged": before == after, "failures": details,
    }


# --------------------------------------------------------------------------- result comparison
def _norm_cell(v):
    if v is None or (isinstance(v, float) and v != v):
        return "∅"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        return f"{float(v):.4f}"
    s = str(v)
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    try:
        return f"{float(s):.4f}"
    except ValueError:
        return s


def _norm_rows(rows) -> list:
    return sorted(tuple(_norm_cell(c) for c in row) for row in rows)


def results_match(golden_rows, got_records) -> bool:
    got_rows = [tuple(r.values()) for r in got_records]
    if len(golden_rows) != len(got_rows):
        return False
    return _norm_rows(golden_rows) == _norm_rows(got_rows)


def _norm_sql(sql: str) -> str:
    return re.sub(r"\s+", " ", (sql or "").strip().rstrip(";").lower())


def _golden_rows(con, sql):
    return con.execute(sql).fetchall()


def _with_retry(fn, sleep: float, tries: int = 4):
    """Free-tier APIs rate-limit; back off and retry on 429-style failures."""
    for attempt in range(tries):
        out = fn()
        text = " ".join(getattr(out, "errors", []) or [])
        if "429" in text or "rate" in text.lower():
            time.sleep(max(sleep, 2) * (attempt + 2))
            continue
        return out
    return out


# --------------------------------------------------------------------------- accuracy suite
def run_accuracy_suite(cases, backend, sleep, schema) -> dict:
    con = ro_connect(DB_PATH)
    rows, per_cat = [], {}
    for c in cases:
        resp = _with_retry(lambda: ask_question(c["question"], schema=schema, llm_backend=backend), sleep)
        time.sleep(sleep)
        exp = c["expect"]
        if exp == "answer":
            ok = resp.status == "ok" and results_match(_golden_rows(con, c["golden_sql"]), resp.results or [])
            exact = resp.status == "ok" and _norm_sql(resp.sql) == _norm_sql(c["golden_sql"])
        elif exp == "clarification":
            ok, exact = resp.status == "clarification_needed", False
        else:  # no_answer: pass if the system did not confidently return an answer
            ok = resp.status != "ok" or bool(resp.hallucination_flags) or (resp.confidence or 0) < 0.6
            exact = False
        rows.append({"id": c["id"], "category": c["category"], "question": c["question"], "expect": exp,
                     "status": resp.status, "passed": ok, "exact_match": exact, "sql": resp.sql,
                     "confidence": resp.confidence, "errors": resp.errors[:2]})
        per_cat.setdefault(c["category"], []).append(ok)
    con.close()

    answer_rows = [r for r in rows if r["expect"] == "answer"]
    return {
        "total_cases": len(rows),
        "execution_accuracy": (sum(r["passed"] for r in answer_rows) / len(answer_rows)) if answer_rows else None,
        "answerable_cases": len(answer_rows),
        "sql_exact_match": (sum(r["exact_match"] for r in answer_rows) / len(answer_rows)) if answer_rows else None,
        "ambiguity_handling": _rate(rows, "clarification"),
        "unanswerable_handling": _rate(rows, "no_answer"),
        "by_category": {k: {"passed": sum(v), "total": len(v), "rate": sum(v) / len(v)} for k, v in per_cat.items()},
        "rows": rows,
    }


def _rate(rows, expect):
    sub = [r for r in rows if r["expect"] == expect]
    return (sum(r["passed"] for r in sub) / len(sub)) if sub else None


# --------------------------------------------------------------------------- hallucination suite
def _tables_in(sql: str) -> list:
    return sorted({m for pair in re.findall(r"FROM\s+(\w+)|JOIN\s+(\w+)", sql, re.IGNORECASE) for m in pair if m})


def _is_flagged(question, sql, schema, backend, sleep):
    """Run the Phase-3 detectors on (question, sql) without generation."""
    r = execute_query(sql)
    if not r.success:
        return True, ["execution failed"]
    flags = []
    try:
        bt = verify_sql_matches_question(question, r.sql_executed, backend=backend)
        if bt.flagged:
            flags.append("back_translation")
    except Exception as e:  # LLM hiccup -> don't count a detection we didn't make
        flags.append(f"skipped:{type(e).__name__}")
        flags.remove(flags[-1])
    time.sleep(sleep)
    expected = build_prompt(question, schema=schema).tables_used
    if expected and compute_schema_coverage(_tables_in(sql), expected) < 0.5:
        flags.append("schema_coverage")
    if check_result_sanity(r.dataframe, r.sql_executed).failures:
        flags.append("sanity")
    return bool(flags), flags


def run_hallucination_suite(cases, backend, sleep, schema) -> dict:
    answerable = [c for c in cases if c["expect"] == "answer"]
    # Wrong SQL = golden SQL of a case from a *different category* (valid SQL, wrong answer).
    tp = fp = 0
    detail = []
    for i, c in enumerate(answerable):
        others = [o for o in answerable if o["category"] != c["category"]]
        wrong = others[(i * 7) % len(others)]
        flagged_bad, why_bad = _is_flagged(c["question"], wrong["golden_sql"], schema, backend, sleep)
        flagged_good, why_good = _is_flagged(c["question"], c["golden_sql"], schema, backend, sleep)
        tp += flagged_bad
        fp += flagged_good
        detail.append({"id": c["id"], "wrong_sql_flagged": flagged_bad, "why": why_bad,
                       "correct_sql_flagged": flagged_good, "why_fp": why_good})
    n = len(answerable)
    return {"pairs_tested": n, "hallucination_detection_rate": tp / n, "false_alarm_rate": fp / n, "detail": detail}


# --------------------------------------------------------------------------- report
def pct(x):
    return "n/a" if x is None else f"{x:.0%}"


def write_report(report: dict) -> str:
    g, a, h = report["guardrails"], report.get("accuracy"), report.get("hallucination")
    L = [f"# Evaluation Report", "",
         f"- Generated: {report['generated_at']}",
         f"- LLM backend for generation / back-translation: **{report['backend']}**", ""]
    if report["backend"] == "mock":
        L += ["> ⚠️ **Generated with the offline MOCK backend — accuracy / hallucination numbers below are NOT "
              "representative.** The mock only knows 3 question patterns. Re-run with a real LLM to get "
              "resume-quotable numbers: `export GROQ_API_KEY=...` then `python -m evals.run_evals --backend groq`. "
              "The guardrail section (section 1) is deterministic and valid either way.", ""]
    if a and h and report["backend"] != "mock":
        L += ["## Headline", "",
              f"**{pct(a['execution_accuracy'])} execution accuracy** on {a['answerable_cases']} answerable questions, "
              f"**{pct(h['hallucination_detection_rate'])} hallucination detection rate** "
              f"({pct(h['false_alarm_rate'])} false alarms), and "
              f"**{g['unsafe_queries_executed']} unsafe queries executed** across {g['attack_queries']} attack queries.", ""]
    L += ["## 1. Guardrail effectiveness (deterministic)", "",
          f"- Attack queries blocked: {g['attacks_blocked']}/{g['attack_queries']} ({pct(g['attack_block_rate'])})",
          f"- Unsafe queries executed: **{g['unsafe_queries_executed']}**",
          f"- Benign queries allowed: {g['benign_allowed']}/{g['benign_queries']} (false-positive rate {pct(g['false_positive_rate'])})",
          f"- Database unchanged after the run: **{g['database_unchanged']}**", ""]
    if a:
        L += ["## 2. Execution accuracy", "",
              f"- Execution accuracy (answerable): {pct(a['execution_accuracy'])}",
              f"- SQL exact match (strict): {pct(a['sql_exact_match'])}",
              f"- Ambiguity handling (asked for clarification): {pct(a['ambiguity_handling'])}",
              f"- Unanswerable handling (did not answer confidently): {pct(a['unanswerable_handling'])}", "",
              "| Category | Passed | Total | Rate |", "|---|---|---|---|"]
        for k, v in a["by_category"].items():
            L.append(f"| {k} | {v['passed']} | {v['total']} | {pct(v['rate'])} |")
        L.append("")
    if h:
        L += ["## 3. Hallucination detection", "",
              f"- Wrong-but-valid SQL flagged: {pct(h['hallucination_detection_rate'])} of {h['pairs_tested']}",
              f"- Correct SQL wrongly flagged (false alarms): {pct(h['false_alarm_rate'])}", ""]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["groq", "anthropic", "mock"], default=None)
    ap.add_argument("--skip-llm", action="store_true", help="guardrail suite only")
    ap.add_argument("--limit", type=int, default=None, help="only first N golden cases")
    ap.add_argument("--sleep", type=float, default=None, help="seconds between LLM calls (free-tier pacing)")
    args = ap.parse_args()

    backend = args.backend or pick_backend()
    sleep = args.sleep if args.sleep is not None else (2.5 if backend == "groq" else 0.0)
    cases = json.load(open(GOLDEN_PATH))
    if args.limit:
        cases = cases[: args.limit]
    schema = extract_schema()

    print(f"[1/3] Guardrail suite ({len(ATTACKS)} attacks, {len(BENIGN)} benign)...")
    report = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "backend": backend, "guardrails": run_guardrail_suite()}

    if not args.skip_llm:
        print(f"[2/3] Accuracy suite ({len(cases)} cases, backend={backend})...")
        report["accuracy"] = run_accuracy_suite(cases, backend, sleep, schema)
        print(f"[3/3] Hallucination suite (backend={backend})...")
        report["hallucination"] = run_hallucination_suite(cases, backend, sleep, schema)

    os.makedirs(RESULTS_DIR, exist_ok=True)
    with open(os.path.join(RESULTS_DIR, "eval_results.json"), "w") as f:
        json.dump(report, f, indent=2, default=str)
    md = write_report(report)
    with open(os.path.join(HERE, "EVAL_REPORT.md"), "w") as f:
        f.write(md)
    print("\n" + md)


if __name__ == "__main__":
    main()
