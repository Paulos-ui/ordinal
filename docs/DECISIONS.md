# Decisions

## 2026-12-14 · Concept: Ordinal
A news and finance intelligence tool: "what happened, in what order, and how are these companies connected." Every answer shows a graph path, a timeline and the source passages.

- **Why this concept:** the brief asks for "which fact stopped being true," and SelfGraph's temporal and supersede features and published graph gains on MultiHop-RAG temporal questions all point the same way.
- **Rejected:**
  - MedHop (medical): only a dev split is public, and the data has known shortcuts.
  - MuSiQue (research): it ships passages per question, so there is no real corpus behind the product.

## Benchmark: MultiHop-RAG (Tang & Yang, 2024)
- 609 news articles and 2,556 queries of four types: inference, comparison, temporal and null. Gold answers are short.
- **Scoring:** normalized exact match on the short gold answer, with no LLM judge. This removes the risk of a judge favoring us.
- **Anti-overtuning:** a fixed-seed dev slice is the only data used while building. Prompts and parameters are frozen before any test run. Every per-query output is published. We report the full set and the test set excluding the dev slice.

## Design principles
- The graph must do the work: traversal, temporal ordering and proving that no evidence exists. It is not just a record store.
- Judges must reach a working product with real data at once, with no sign-in wall.
- Make no claim without a held-out number someone else can rerun.
- Verify the live HydraDB round trip before building on it.

## 2026-12-15 · Model: Claude Haiku 5.5
- Model: `claude-haiku-5-5` at $0.10 input / $0.50 output per 1M tokens, the lowest-cost Claude API model.
- Effort `low` for both systems.
- One model answers for the baseline and for Ordinal, and SelfGraph also uses it for graph extraction, so the comparison isolates retrieval.
- Calls go through the official Anthropic SDK. SelfGraph extraction uses litellm with `provider="anthropic"`.

## Fair baseline
- Same chunks, same LLM, same number of passages in context, and the same answer prompt shape.
- Retrieval: hybrid BM25 plus dense embeddings with reciprocal-rank fusion. Fusion is a standard, strong setup, so the baseline is not a straw man.

## 2026-12-15 · Graph build: parallel extraction, single writer
- Measured: one article alone took ~24 s (~8 s of HydraDB queries). With 8 concurrent `insert.text` writers each article took 10–14 min; HydraDB logs showed repeated full-vertex-scan plans from SelfGraph's lookup queries (`MATCH (n) WHERE n.id IN $iids …`) contending.
- Fix: run SelfGraph's own LLM extractor in parallel (12 workers, no DB writes), cache each `Extraction` to `data/cache/extractions/<id>.json`, and store with one writer via `insert.text(..., facts=extraction)`, which keeps source and chunk provenance. Measured after the fix: 30 articles in 128 s, ~3 s per write, 0 failures.
- Relies on `SelfGraph._build_extractor` (private in 0.3.0); worth an upstream issue asking for a public extract-only call.
- HydraDB's local-disk store could not be reopened after the WSL crash (`PutMode::Update not yet implemented by LocalFileSystem`); the old store was moved aside and the graph rebuilt on a fresh one.
- 03:10: WSL ran out of memory (the baseline's embedding job peaked at 2.7 GB on a 3.8 GB VM). HydraDB stalled, lost its writer lease ("cell cell-0 is not owned by this node") and could not take it back on the same local-disk store. The graph was rebuilt on a fresh store from cached extractions. Rules since then: no other heavy job in WSL during a build; embeddings use batch 16 and 2 threads.
- Deployment risk: HydraDB 0.5.0's local-file store cannot reopen after an unclean stop. A hosted instance needs either an S3-compatible object store or a rebuild step on boot (fast with cached extractions).
