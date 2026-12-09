"""Text-to-SQL with guardrails and hallucination detection."""
import os


def _load_dotenv() -> None:
    """Minimal .env loader: KEY=VALUE lines from <project>/.env (does not override real env vars)."""
    path = os.path.join(os.path.dirname(__file__), "..", ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()
