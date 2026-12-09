"""
history_store.py
------------------
Phase 4: SQLite-backed query history + feedback (separate from the read-only
DuckDB analytics DB). Feedback powers the flywheel: correct -> few-shot examples,
incorrect -> regression test candidates.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone

HISTORY_DB_PATH = os.path.abspath(os.environ.get(
    "HISTORY_DB_PATH", os.path.join(os.path.dirname(__file__), "..", "data", "history.db")
))

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS queries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at      TEXT NOT NULL,
    question        TEXT NOT NULL,
    status          TEXT NOT NULL,
    sql             TEXT,
    explanation     TEXT,
    confidence      REAL,
    row_count       INTEGER,
    execution_time_ms REAL,
    hallucination_flags_json TEXT,
    results_preview_json TEXT
);

CREATE TABLE IF NOT EXISTS feedback (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    query_id        INTEGER NOT NULL REFERENCES queries(id),
    is_correct      INTEGER NOT NULL,
    note            TEXT,
    created_at      TEXT NOT NULL
);
"""


@dataclass
class HistoryEntry:
    id: int
    created_at: str
    question: str
    status: str
    sql: str | None
    explanation: str | None
    confidence: float | None
    row_count: int | None
    execution_time_ms: float | None
    hallucination_flags: list[str] = field(default_factory=list)
    results_preview: list[dict] = field(default_factory=list)
    feedback: str | None = None


@contextmanager
def _connect(db_path: str = HISTORY_DB_PATH):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(db_path: str = HISTORY_DB_PATH) -> None:
    with _connect(db_path) as conn:
        conn.executescript(SCHEMA_SQL)


def record_query(response, db_path: str = HISTORY_DB_PATH) -> int:
    init_db(db_path)
    preview = (response.results or [])[:5]
    with _connect(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO queries (created_at, question, status, sql, explanation, "
            "confidence, row_count, execution_time_ms, hallucination_flags_json, "
            "results_preview_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                datetime.now(timezone.utc).isoformat(), response.question, response.status,
                response.sql, response.explanation, response.confidence, response.row_count,
                response.execution_time_ms, json.dumps(response.hallucination_flags or []),
                json.dumps(preview, default=str),
            ),
        )
        return cur.lastrowid


def record_feedback(query_id: int, is_correct: bool, note: str | None = None,
                     db_path: str = HISTORY_DB_PATH) -> None:
    init_db(db_path)
    with _connect(db_path) as conn:
        exists = conn.execute("SELECT 1 FROM queries WHERE id = ?", (query_id,)).fetchone()
        if not exists:
            raise ValueError(f"No query with id={query_id} to attach feedback to.")
        conn.execute(
            "INSERT INTO feedback (query_id, is_correct, note, created_at) VALUES (?, ?, ?, ?)",
            (query_id, int(is_correct), note, datetime.now(timezone.utc).isoformat()),
        )


def _row_to_entry(row: sqlite3.Row, feedback_by_query: dict[int, str]) -> HistoryEntry:
    return HistoryEntry(
        id=row["id"], created_at=row["created_at"], question=row["question"],
        status=row["status"], sql=row["sql"], explanation=row["explanation"],
        confidence=row["confidence"], row_count=row["row_count"],
        execution_time_ms=row["execution_time_ms"],
        hallucination_flags=json.loads(row["hallucination_flags_json"] or "[]"),
        results_preview=json.loads(row["results_preview_json"] or "[]"),
        feedback=feedback_by_query.get(row["id"]),
    )


def get_recent_queries(limit: int = 20, db_path: str = HISTORY_DB_PATH) -> list[HistoryEntry]:
    init_db(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM queries ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        feedback_rows = conn.execute(
            "SELECT query_id, is_correct FROM feedback f1 WHERE id = "
            "(SELECT MAX(id) FROM feedback f2 WHERE f2.query_id = f1.query_id)"
        ).fetchall()
        feedback_by_query = {r[0]: ("correct" if r[1] else "incorrect") for r in feedback_rows}
    return [_row_to_entry(r, feedback_by_query) for r in rows]


def get_few_shot_candidates(db_path: str = HISTORY_DB_PATH, limit: int = 20) -> list[dict]:
    init_db(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT q.question, q.sql FROM queries q JOIN feedback f ON f.query_id = q.id "
            "WHERE f.is_correct = 1 AND q.sql IS NOT NULL ORDER BY f.id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [{"question": r["question"], "sql": r["sql"]} for r in rows]


def get_regression_candidates(db_path: str = HISTORY_DB_PATH, limit: int = 20) -> list[dict]:
    init_db(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT q.question, q.sql, f.note FROM queries q JOIN feedback f ON f.query_id = q.id "
            "WHERE f.is_correct = 0 ORDER BY f.id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [{"question": r["question"], "wrong_sql": r["sql"], "note": r["note"]} for r in rows]
