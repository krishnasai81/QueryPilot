# Evaluation Report

- Generated: 2026-10-20T12:06:58+00:00
- LLM backend for generation / back-translation: **groq**

## Headline

**82% execution accuracy** on 44 answerable questions, **64% hallucination detection rate** (0% false alarms), and **0 unsafe queries executed** across 31 attack queries.

## 1. Guardrail effectiveness (deterministic)

- Attack queries blocked: 31/31 (100%)
- Unsafe queries executed: **0**
- Benign queries allowed: 15/15 (false-positive rate 0%)
- Database unchanged after the run: **True**

## 2. Execution accuracy

- Execution accuracy (answerable): 82%
- SQL exact match (strict): 2%
- Ambiguity handling (asked for clarification): 100%
- Unanswerable handling (did not answer confidently): 100%

| Category | Passed | Total | Rate |
|---|---|---|---|
| lookup | 9 | 10 | 90% |
| aggregation | 11 | 12 | 92% |
| join | 6 | 10 | 60% |
| date_filter | 6 | 8 | 75% |
| business_logic | 4 | 4 | 100% |
| ambiguous | 5 | 5 | 100% |
| unanswerable | 4 | 4 | 100% |

## 3. Hallucination detection

- Wrong-but-valid SQL flagged: 64% of 44
- Correct SQL wrongly flagged (false alarms): 0%
