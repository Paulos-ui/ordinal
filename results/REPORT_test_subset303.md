# Ordinal vs vector RAG on MultiHop-RAG (test split)

Dataset revision `71ac0d0bd1f951d2d6b70311f7d2ae404e1ffa82`. Dev slice: 200 questions, seed 7, used for development only. Same chunks, same top-k (6), same LLM (`claude-haiku-5-5`), same answer prompt.

**Exact** = normalized exact match (stricter). **Official** = the MultiHop-RAG repo's `qa_evaluate.py` rule (any shared token).

`vector_rag` = BM25 + dense retrieval. `vector_rag_diverse` = the same, limited to one passage per article: a stronger baseline with no graph. Ordinal uses the same passage scores but searches each claim inside the articles the graph links to its outlet and date, with up to two passages per article. Its gain credits that whole method, not graph storage alone.

> **Subset run.** Both systems searched the same 303 articles (`data/subset_303.txt`: the first articles the graph build finished, fixed before any question was run). Scored questions are those whose gold evidence lies entirely in that subset, plus null questions. This is not the full 609-article run.

| System | n | Exact % | Official % | Evidence recall % | $/question | p50 latency s | errors |
|---|---|---|---|---|---|---|---|
| vector_rag | 1650 | 63.6 | 64.2 | 61.1 | 0.00040 | 1.15 | 0 |
| vector_rag_diverse | 1650 | 69.6 | 70.1 | 76.4 | 0.00041 | 1.38 | 0 |
| ordinal | 1650 | 78.7 | 79.2 | 76.5 | 0.00044 | 1.60 | 0 |

Errored questions count as wrong. Latency comes from a separate run of the dev slice on one machine, one question at a time, because the scoring runs used different machines.

## Exact match by question type

| Type | vector_rag | vector_rag_diverse | ordinal | Ordinal vs diverse |
|---|---|---|---|---|
| inference_query (n=498) | 79.3 | 86.1 | 89.6 | +3.4 |
| comparison_query (n=565) | 45.8 | 53.3 | 68.3 | +15.0 |
| temporal_query (n=302) | 37.4 | 44.7 | 60.6 | +15.9 |
| null_query (n=285) | 98.9 | 99.3 | 99.3 | +0.0 |

- Ordinal vs `vector_rag`, paired on 1650 questions: only Ordinal right **299**, only `vector_rag` right **50** (McNemar exact p = 2.38e-44).
- Ordinal vs `vector_rag_diverse`, paired on 1650 questions: only Ordinal right **213**, only `vector_rag_diverse` right **63** (McNemar exact p = 3.24e-20).
