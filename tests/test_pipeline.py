import app.llm_client as llm
from app.pipeline import ask_question
from app.schema_extractor import extract_schema

SCHEMA = extract_schema()


def test_ambiguous_question_asks_for_clarification():
    r = ask_question("What is our total revenue?", schema=SCHEMA)
    assert r.status == "clarification_needed" and len(r.clarification["interpretations"]) >= 2


def test_normal_question_returns_results_and_confidence():
    r = ask_question("What are the top 5 products by units sold?", schema=SCHEMA, llm_backend="mock")
    assert r.status == "ok" and r.row_count == 5 and 0 < r.confidence <= 1


def test_cross_validation_agrees_on_equivalent_sql():
    r = ask_question("Which country has the most active customers?", schema=SCHEMA,
                     llm_backend="mock", run_multi_query_validation=True)
    sigs = {s["name"]: s["score"] for s in r.confidence_breakdown["signals"]}
    assert sigs["multi_query_agreement"] == 1.0


def test_wrong_sql_is_flagged(monkeypatch):
    orig = llm._call_mock

    def wrong(prompt):
        out = orig(prompt)
        out.sql, out.tables_used = "SELECT COUNT(*) AS n FROM customers;", ["customers"]
        return out

    monkeypatch.setattr(llm, "_call_mock", wrong)
    r = ask_question("What are the top 5 products by units sold?", schema=SCHEMA, llm_backend="mock")
    assert r.hallucination_flags


def test_llm_failure_is_a_structured_error_not_a_crash(monkeypatch):
    def boom(prompt, backend=None, model=None):
        raise RuntimeError("429 rate limit")

    monkeypatch.setattr("app.pipeline.generate_sql", boom)
    r = ask_question("List the distinct product categories.", schema=SCHEMA, llm_backend="groq")
    assert r.status == "error" and "429" in r.errors[0]
