"""Verifies the Groq backend's request/response handling against a fake OpenAI-compatible client."""
import json
import sys
import types

import app.llm_client as llm


def _fake_openai(arguments: str):
    class Fn:  # tool call function
        def __init__(self): self.arguments = arguments
    class Call:
        def __init__(self): self.function = Fn()
    class Msg:
        def __init__(self): self.tool_calls = [Call()]
    class Choice:
        def __init__(self): self.message = Msg()
    class Resp:
        def __init__(self): self.choices = [Choice()]
    seen = {}
    class Completions:
        def create(self, **kw):
            seen.update(kw)
            return Resp()
    class Chat:
        def __init__(self): self.completions = Completions()
    class OpenAI:
        def __init__(self, **kw):
            seen["client_kwargs"] = kw
            self.chat = Chat()
    return types.SimpleNamespace(OpenAI=OpenAI), seen


def test_groq_call_parses_tool_call(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    payload = json.dumps({"sql": "SELECT 1", "explanation": "x", "confidence": 0.7, "tables_used": []})
    fake, seen = _fake_openai(payload)
    monkeypatch.setitem(sys.modules, "openai", fake)
    out = llm.generate_sql("prompt", backend="groq")
    assert out.sql == "SELECT 1" and out.raw_backend == "groq" and out.confidence == 0.7
    assert seen["client_kwargs"]["base_url"] == "https://api.groq.com/openai/v1"
    assert seen["tool_choice"]["function"]["name"] == "generate_sql"


def test_backend_autoselect(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert llm.pick_backend() == "mock"
    monkeypatch.setenv("GROQ_API_KEY", "gsk_x")
    assert llm.pick_backend() == "groq"
