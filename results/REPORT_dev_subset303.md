# Ordinal vs vector RAG on MultiHop-RAG (dev split)

Dataset revision `71ac0d0bd1f951d2d6b70311f7d2ae404e1ffa82`. Dev slice: 200 questions, seed 7, used for development only. Same chunks, same top-k (6), same LLM (`claude-haiku-5-5`), same answer prompt.

**Exact** = normalized exact match (stricter). **Official** = the MultiHop-RAG repo's `qa_evaluate.py` rule (any shared token).

`vector_rag` = BM25 + dense retrieval. `vector_rag_diverse` = the same, limited to one passage per article: a stronger baseline with no graph. Ordinal ranks with the same scores under the same limit, so its difference from `vector_rag_diverse` is what the graph adds.

> **Subset run.** Both systems searched the same 303 articles (`data/subset_303.txt`: the first articles the graph build finished, fixed before any question was run). Scored questions are those whose gold evidence lies entirely in that subset, plus null questions. This is not the full 609-article run.

| System | n | Exact % | Official % | Evidence recall % | $/question | p50 latency s | errors |
|---|---|---|---|---|---|---|---|
| vector_rag | 147 | 61.2 | 60.5 | 59.2 | 0.00040 | 2.31 | 0 |
| vector_rag_diverse | 147 | 70.1 | 69.4 | 77.0 | 0.00041 | 2.29 | 0 |
| ordinal | 147 | 80.3 | 81.0 | 77.5 | 0.00043 | 4.04 | 0 |

## Exact match by question type

| Type | vector_rag | vector_rag_diverse | ordinal | Ordinal vs diverse |
|---|---|---|---|---|
| inference_query (n=56) | 73.2 | 87.5 | 89.3 | +1.8 |
| comparison_query (n=43) | 51.2 | 60.5 | 76.7 | +16.3 |
| temporal_query (n=32) | 34.4 | 37.5 | 62.5 | +25.0 |
| null_query (n=16) | 100.0 | 100.0 | 93.8 | -6.2 |

- Ordinal vs `vector_rag`, paired on 147 questions: only Ordinal right **34**, only `vector_rag` right **6** (McNemar exact p = 8.36e-06).
- Ordinal vs `vector_rag_diverse`, paired on 147 questions: only Ordinal right **20**, only `vector_rag_diverse` right **5** (McNemar exact p = 0.00408).
