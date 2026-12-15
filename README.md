# Ordinal

**Answers from the news that show which article said what, and when.**

Ordinal turns a news corpus into a temporal knowledge graph on [HydraDB](https://github.com/hydra-db/hydradb). It uses [SelfGraph](https://github.com/hydra-db/selfgraph) to build the graph. It answers multi-document questions by walking the graph:

- outlet → dated article
- entity → article
- articles ordered in time

Every answer shows its graph path and its source passages. It is benchmarked against a fair vector-RAG baseline on [MultiHop-RAG](https://arxiv.org/abs/2401.15391).

Built for *Prove It: the HydraDB Hackathon* (Dec 2026).

## Who it is for

The users are people who answer questions that span many articles, and who must cite where each fact came from:

- equity and credit analysts
- newsroom research desks
- compliance and due-diligence teams
- OSINT analysts

Their questions are about *order* and *connection*:

- "Did TechCrunch report this before The Verge?"
- "Which company did both outlets say was being sued?"
- "Did the coverage change between October and November?"

Vector search returns passages that sound similar. It cannot tell which outlet published what on which date, and it cannot tell that a question names an article that does not exist.

## Status and results

Work in progress:

- The graph currently covers **303 of the 609** MultiHop-RAG articles (listed in `data/subset_303.txt`).
- **No benchmark results are published yet**, so this README makes no claim that Ordinal beats vector RAG.
- A subset run (`CORPUS_SUBSET=data/subset_303.txt`) gives both systems the same 303 articles and scores only questions whose gold evidence lies inside them, plus null questions. Its report is labelled as a subset.

`make eval` runs the full pipeline and writes `results/REPORT_test.md`.

## How it works

```
(Publisher) <-PUBLISHED_BY {date}- (Article) -MENTIONS-> (Entity) -extracted relation-> (Entity)
```

1. **Build:** `bench/build_graph.py` handles each of the 609 articles in two steps.
   - SelfGraph's LLM extraction (`insert.text`) writes entities, relations and chunk provenance to HydraDB. Each item is stamped with `event_time` = the article's publication time.
   - Structured facts (`insert.facts`) add the Article → Publisher and Article → Entity layer.
2. **Anchor:** `bench/ordinal.py` finds the outlets, dates and entities a question names. Entity names are read from HydraDB once and matched in memory.
3. **Walk:** the question is split into claims, one per outlet. Each claim follows Publisher → articles on that date in HydraDB and is searched only inside those articles. Articles reached by the question's entities rank higher. Passage scores are the baseline's own.
4. **Order and check:** passages go to the model in publication order, together with the graph's facts. If the question names an outlet and date that no article matches, a graph note says so.

## Fairness of the comparison

| | Strong RAG baseline (`vector_rag_diverse`) | Ordinal |
|---|---|---|
| Text | 220-word chunks, each prefixed with `[outlet \| date \| title]` | same |
| Passage scores | BM25 + `BAAI/bge-small-en-v1.5`, reciprocal-rank fusion | same scores |
| Where it looks | whole corpus, one passage per article | each claim inside its outlet's dated articles, via HydraDB |
| Passages to the model | 6 | 6 (plus a short graph-facts block, counted in cost) |
| Model and prompt | Claude Haiku 5.5, effort `low`, shared prompt in `bench/common.py` | same |

Plain hybrid RAG (`vector_rag`) is reported too. The one-passage-per-article rule made RAG much stronger on the dev slice, so Ordinal is judged against that version.

Development used only a fixed 200-question dev slice (seed 7). Headline numbers will come from the other 2,356 questions. Scores are reported two ways:

- **Exact match** (strict).
- **Official metric**: the MultiHop-RAG repository's `qa_evaluate.py` rule, which accepts any shared token.

## Reproduce

Requirements: Linux, macOS or WSL; Docker; [uv](https://docs.astral.sh/uv/); `make`; an Anthropic API key.

```bash
cp .env.example .env              # set LLM_API_KEY (and LLM_MODEL=claude-haiku-5-5)
make eval                         # data -> HydraDB -> graph -> both systems -> results/REPORT_test.md
make dev                          # the dev slice only
```

`make eval` runs these steps:

1. Downloads the dataset pinned to Hugging Face revision `71ac0d0b…` and verifies its checksums.
2. Starts HydraDB 0.5.0 from the official image.
3. Builds the graph (resumable).
4. Runs both systems. Each step skips work that is already done.

Every per-question output, with tokens, cost and latency, is written to `results/*.jsonl`.

## Run the app

```bash
uv run uvicorn app.server:app --port 8000
```

The app has three pages:

- **Ask:** an answer, the anchors, and a timeline of the cited passages with their graph paths, next to vector RAG's answer.
- **Benchmark:** the results from `results/`.
- **About:** the method and its limits.

## Environment variables

See `.env.example`. These are key names only; never commit `.env`.

## Limitations

- The corpus is fixed: 303 of the 609 MultiHop-RAG articles, news from Sep–Dec 2023. The app does not yet ingest new documents.
- An outlet and date filter could also be built on document metadata; the result credits the whole method, not graph storage alone.
- Extraction quality bounds the graph. A missed entity means a missed anchor.
- Results are for one model, Claude Haiku 5.5.
- HydraDB is run as a single local node. The benchmark does not test HydraDB at scale.

## Credits and licences

- **MultiHop-RAG:** Yixuan Tang and Yi Yang (2024), dataset licence ODC-BY.
- **HydraDB:** Elastic License 2.0. **SelfGraph:** see its repository.
- **Fonts:** Newsreader and IBM Plex Mono (SIL Open Font License), served by Google Fonts.
