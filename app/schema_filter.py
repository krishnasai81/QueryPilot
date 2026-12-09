"""
schema_filter.py
-----------------
Phase 1, Step 3: Implement schema filtering.

For large databases, sending the *entire* schema to the LLM wastes context
and confuses generation. This module scores each table's relevance to the
user's question and keeps only tables above a similarity threshold (plus
anything reachable from them by a single foreign-key hop, so JOINs stay
possible).

Note on embeddings: the brief calls for "embed the user question, embed
table/column descriptions". In production you'd use a real embedding model
(OpenAI/Anthropic/sentence-transformers). This module exposes a
`similarity_fn` seam so you can swap TF-IDF for a real embedding-based
cosine-similarity function without touching callers — TF-IDF is used by
default so the project runs fully offline with no API key / model download.
"""

from __future__ import annotations

from dataclasses import dataclass

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.schema_extractor import DatabaseSchema, TableInfo

DEFAULT_SIMILARITY_THRESHOLD = 0.05  # tables scoring below this are dropped
MIN_TABLES_KEPT = 1                  # always keep at least the top-N even if all score low
TOP_N_FLOOR = 2


@dataclass
class TableRelevance:
    table: str
    score: float
    included: bool
    reason: str


def _table_document(table: TableInfo) -> str:
    """Flatten a table's name/description/columns into one string for
    similarity scoring against the question."""
    parts = [table.name, table.name.replace("_", " ")]
    if table.description:
        parts.append(table.description)
    for col in table.columns:
        parts.append(col.name)
        parts.append(col.name.replace("_", " "))
        if col.description:
            parts.append(col.description)
        if col.sample_values:
            parts.extend(str(v) for v in col.sample_values)
    return " ".join(parts)


def _tfidf_similarity(question: str, documents: list[str]) -> list[float]:
    """Default similarity_fn: TF-IDF cosine similarity, no external calls."""
    vectorizer = TfidfVectorizer(stop_words="english")
    matrix = vectorizer.fit_transform([question] + documents)
    question_vec, doc_vecs = matrix[0:1], matrix[1:]
    return cosine_similarity(question_vec, doc_vecs)[0].tolist()


def _expand_with_fk_neighbors(schema: DatabaseSchema, kept_tables: set[str]) -> set[str]:
    """Pull in any table one FK-hop away from a kept table, in either
    direction, so generated JOINs have both sides of the relationship
    available even if the neighbor scored low on its own."""
    expanded = set(kept_tables)
    for table_name in list(kept_tables):
        table = schema.tables.get(table_name)
        if not table:
            continue
        for col in table.columns:
            if col.foreign_key:
                expanded.add(col.foreign_key.split(".")[0])
        # reverse direction: tables that reference this one
        for other_name, other_table in schema.tables.items():
            for col in other_table.columns:
                if col.foreign_key and col.foreign_key.split(".")[0] == table_name:
                    expanded.add(other_name)
    return expanded


def filter_relevant_tables(
    question: str,
    schema: DatabaseSchema,
    threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
    similarity_fn=_tfidf_similarity,
    include_fk_neighbors: bool = True,
) -> list[TableRelevance]:
    """Return relevance info for every table, sorted by score descending.

    Callers typically use `[r.table for r in results if r.included]` to get
    the table names to hand to the prompt constructor.
    """
    table_names = list(schema.tables.keys())
    documents = [_table_document(schema.tables[name]) for name in table_names]
    scores = similarity_fn(question, documents)

    ranked = sorted(zip(table_names, scores), key=lambda p: p[1], reverse=True)

    above_threshold = {name for name, score in ranked if score >= threshold}
    # Safety net: if the question is oddly phrased and nothing clears the
    # threshold, still keep the top few tables rather than sending nothing.
    if len(above_threshold) < MIN_TABLES_KEPT:
        above_threshold = {name for name, _ in ranked[:TOP_N_FLOOR]}

    if include_fk_neighbors:
        final_kept = _expand_with_fk_neighbors(schema, above_threshold)
    else:
        final_kept = above_threshold

    results = []
    for name, score in ranked:
        included = name in final_kept
        if name in above_threshold:
            reason = f"similarity {score:.3f} >= threshold {threshold}"
        elif included:
            reason = "pulled in as a foreign-key neighbor of a relevant table"
        else:
            reason = f"similarity {score:.3f} below threshold {threshold}"
        results.append(TableRelevance(table=name, score=score, included=included, reason=reason))

    return results


if __name__ == "__main__":
    from app.schema_extractor import extract_schema

    schema = extract_schema()
    for q in [
        "What is the total revenue by country?",
        "Which products have the highest profit margin?",
        "List customers who signed up last month",
    ]:
        print(f"Q: {q}")
        for r in filter_relevant_tables(q, schema):
            flag = "KEEP" if r.included else "drop"
            print(f"  [{flag}] {r.table:15s} {r.score:.3f}  ({r.reason})")
        print()
