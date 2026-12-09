"""
api.py
-------
Phase 4: FastAPI backend.

  POST /v1/query     - question -> SQL, results, confidence, warnings
  GET  /v1/schema    - extracted database schema
  GET  /v1/history   - past queries + feedback
  POST /v1/execute   - run raw/edited SQL through the SAME safety pipeline
  POST /v1/feedback  - mark a past query correct/incorrect
  GET  /health       - liveness + which LLM backend is active

Run:  uvicorn app.api:app --port 8000
"""

from __future__ import annotations

import logging
import os
import traceback
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.guardrails import GuardrailConfig
from app.connections import create_user_engine, test_connection
from app.history_store import get_recent_queries, init_db, record_feedback, record_query
from app.llm_client import pick_backend
from app.pipeline import QueryResponse, ask_question, df_to_records
from app.sandbox_executor import execute_query
from app.schema_extractor import DatabaseSchema, extract_schema

logger = logging.getLogger("api")

_schema: DatabaseSchema | None = None


def _get_schema() -> DatabaseSchema:
    global _schema
    if _schema is None:
        _schema = extract_schema()
    return _schema


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.db import ensure_database

    ensure_database()
    init_db()
    _get_schema()
    yield


app = FastAPI(
    title="Text-to-SQL API",
    description="Natural language to SQL with guardrails and hallucination detection.",
    version="1.0.0",
    lifespan=lifespan,
)

_allowed_origins = [origin.strip() for origin in os.environ.get(
    "FRONTEND_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
).split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return the real exception type/message (and log the traceback) instead of an
    opaque 'Internal Server Error' — essential for debugging locally."""
    logger.error(f"Unhandled exception on {request.method} {request.url.path}:\n{traceback.format_exc()}")
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "llm_backend": pick_backend()}


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=1)
    database_url: str | None = Field(default=None, max_length=2000)
    selected_tables: list[str] | None = None
    run_multi_query_validation: bool = False


class QueryAPIResponse(BaseModel):
    query_id: int | None
    status: str
    question: str
    sql: str | None = None
    explanation: str | None = None
    results: list[dict[str, Any]] | None = None
    row_count: int | None = None
    execution_time_ms: float | None = None
    clarification: dict | None = None
    confidence: float | None = None
    confidence_breakdown: dict | None = None
    hallucination_flags: list[str] = []
    errors: list[str] = []
    warnings: list[str] = []


@app.post("/v1/query", response_model=QueryAPIResponse)
def query_endpoint(req: QueryRequest) -> QueryAPIResponse:
    engine = None
    try:
        if req.database_url:
            engine = create_user_engine(req.database_url)
            schema = extract_schema(engine=engine, include_samples=False)
            dialect = engine.dialect.name
        else:
            schema = _get_schema()
            dialect = "duckdb"
        if req.selected_tables is not None:
            if not req.selected_tables:
                raise HTTPException(status_code=400, detail="Select at least one table before querying.")
            allowed_tables = set(req.selected_tables)
            schema.tables = {name: table for name, table in schema.tables.items() if name in allowed_tables}
        response: QueryResponse = ask_question(
            req.question, schema=schema,
            run_multi_query_validation=req.run_multi_query_validation,
            engine=engine, dialect=dialect,
        )
        query_id = None
        if response.status != "clarification_needed":
            query_id = record_query(response)
        return QueryAPIResponse(query_id=query_id, **response.__dict__)
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Database query request failed: %s", type(exc).__name__)
        raise HTTPException(status_code=400, detail="Could not use this database connection. Verify the URL, network access, TLS settings, and read-only permissions.") from None
    finally:
        if engine is not None:
            engine.dispose()


class ColumnSchema(BaseModel):
    name: str
    type: str
    is_primary_key: bool
    foreign_key: str | None
    sample_values: list[Any]
    description: str | None


class TableSchema(BaseModel):
    name: str
    description: str | None
    columns: list[ColumnSchema]


class DatabaseConnectionRequest(BaseModel):
    database_url: str = Field(..., min_length=10, max_length=2000)



@app.post("/v1/connections/test")
def connection_test_endpoint(req: DatabaseConnectionRequest) -> dict:
    try:
        result = test_connection(req.database_url)

        return {
            "success": result.ok,
            "dialect": result.dialect,
            "message": result.message
        }

    except Exception as exc:
        logger.exception(
            "Database connection test failed: %s",
            type(exc).__name__
        )

        # Detailed diagnostics only in local development.
        if os.getenv("APP_ENV", "development") == "development":
            detail = f"{type(exc).__name__}: {str(exc)}"
        else:
            detail = (
                "Connection failed. Check credentials, network, "
                "TLS settings and database permissions."
            )

        raise HTTPException(
            status_code=400,
            detail=detail
        ) from None



@app.post("/v1/connections/schema", response_model=list[TableSchema])
def connected_schema_endpoint(req: DatabaseConnectionRequest) -> list[TableSchema]:
    engine = None
    try:
        engine = create_user_engine(req.database_url)
        schema = extract_schema(engine=engine, include_samples=False)
        return [TableSchema(name=t.name, description=t.description, columns=[
            ColumnSchema(name=c.name, type=c.type, is_primary_key=c.is_primary_key,
                         foreign_key=c.foreign_key, sample_values=[str(v) for v in c.sample_values],
                         description=c.description) for c in t.columns
        ]) for t in schema.tables.values()]
    except Exception:
        logger.warning("Schema discovery failed.")
        raise HTTPException(status_code=400, detail="Connected, but schema discovery failed. Check that the account can read table metadata.") from None
    finally:
        if engine is not None:
            engine.dispose()


@app.get("/v1/schema", response_model=list[TableSchema])
def schema_endpoint() -> list[TableSchema]:
    schema = _get_schema()
    return [
        TableSchema(
            name=t.name, description=t.description,
            columns=[
                ColumnSchema(
                    name=c.name, type=c.type, is_primary_key=c.is_primary_key,
                    foreign_key=c.foreign_key, sample_values=[str(v) for v in c.sample_values],
                    description=c.description,
                ) for c in t.columns
            ],
        ) for t in schema.tables.values()
    ]


class HistoryAPIEntry(BaseModel):
    id: int
    created_at: str
    question: str
    status: str
    sql: str | None
    confidence: float | None
    row_count: int | None
    hallucination_flags: list[str]
    feedback: str | None


@app.get("/v1/history", response_model=list[HistoryAPIEntry])
def history_endpoint(limit: int = 20) -> list[HistoryAPIEntry]:
    return [
        HistoryAPIEntry(
            id=e.id, created_at=e.created_at, question=e.question, status=e.status,
            sql=e.sql, confidence=e.confidence, row_count=e.row_count,
            hallucination_flags=e.hallucination_flags, feedback=e.feedback,
        ) for e in get_recent_queries(limit=limit)
    ]


class ExecuteRequest(BaseModel):
    sql: str = Field(..., min_length=1)
    database_url: str | None = Field(default=None, max_length=2000)


class ExecuteAPIResponse(BaseModel):
    success: bool
    sql_executed: str | None
    results: list[dict[str, Any]] | None
    row_count: int | None
    execution_time_ms: float | None
    errors: list[str]
    warnings: list[str]


@app.post("/v1/execute", response_model=ExecuteAPIResponse)
def execute_endpoint(req: ExecuteRequest) -> ExecuteAPIResponse:
    engine = None
    try:
        engine = create_user_engine(req.database_url) if req.database_url else None
        result = execute_query(req.sql, guardrail_config=GuardrailConfig(), engine=engine)
        records = df_to_records(result.dataframe) if result.dataframe is not None else None
        return ExecuteAPIResponse(
            success=result.success, sql_executed=result.sql_executed, results=records,
            row_count=result.row_count, execution_time_ms=result.execution_time_ms,
            errors=result.errors, warnings=result.warnings,
        )
    finally:
        if engine is not None:
            engine.dispose()


class FeedbackRequest(BaseModel):
    query_id: int
    is_correct: bool
    note: str | None = None


@app.post("/v1/feedback")
def feedback_endpoint(req: FeedbackRequest) -> dict:
    try:
        record_feedback(req.query_id, req.is_correct, req.note)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"status": "recorded", "query_id": req.query_id}
