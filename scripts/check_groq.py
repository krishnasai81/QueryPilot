"""
Verify your free Groq key + tool calling work BEFORE running the app.

    python scripts/check_groq.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app  # noqa: F401  (loads .env)

key = os.environ.get("GROQ_API_KEY")
if not key:
    sys.exit("GROQ_API_KEY not set.\n  1) Get a free key: https://console.groq.com/keys\n"
             "  2) Copy .env.example to .env and paste it, or run:  set GROQ_API_KEY=gsk_...  (Windows)")

from app.llm_client import generate_sql  # noqa: E402
from app.prompt_constructor import build_prompt  # noqa: E402
from app.db import ensure_database  # noqa: E402

ensure_database()
prompt = build_prompt("What are the top 5 products by units sold?").prompt
try:
    out = generate_sql(prompt, backend="groq")
except Exception as e:
    sys.exit(f"Groq call failed: {type(e).__name__}: {e}\n"
             "- 401 => bad key.  429 => free-tier rate limit, wait a minute.\n"
             "- 404/model error => set GROQ_MODEL in .env to a current model from https://console.groq.com/docs/models")
print("Groq OK  ✔")
print("SQL        :", out.sql)
print("Explanation:", out.explanation)
print("Confidence :", out.confidence, "| tables:", out.tables_used)
