<img src="app/static/logo.svg" width="72" alt="Ordinal logo">

# Ordinal

**Answers from the news that show which article said what, and when.**

Ordinal turns a news corpus into a temporal knowledge graph on [HydraDB](https://github.com/hydra-db/hydradb). It uses [SelfGraph](https://github.com/hydra-db/selfgraph) to build the graph. It answers multi-document questions by walking the graph:

- outlet → dated article
- entity → article
- articles ordered in time

Every answer shows its graph path and its source passages. It is benchmarked against a fair vector-RAG baseline on [MultiHop-RAG](https://arxiv.org/abs/2401.15391).

**Live:** [ordinal-roan.vercel.app](https://ordinal-roan.vercel.app) (served directly from Railway at [ordinal-production-c44e3ceb.up.railway.app](https://ordinal-production-c44e3ceb.up.railway.app))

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

## Results

1,650 held-out MultiHop-RAG questions, none used while building. Same articles, passages, model and prompt for every system.

| | Plain RAG | Strong RAG | **Ordinal** |
|---|---|---|---|
| **Exact match, all 1,650** | 63.6% | 69.6% | **78.7%** |
| Official metric | 64.2% | 70.1% | **79.2%** |
| Before/after questions (302) | 37.4% | 44.7% | **60.6%** |
| Comparison questions (565) | 45.8% | 53.3% | **68.3%** |
| Who/which questions (498) | 79.3% | 86.1% | **89.6%** |
| No answer in the corpus (285) | 98.9% | 99.3% | 99.3% |
| Cost per question | $0.00040 | $0.00041 | $0.00044 |
| Median time per question | 1.15 s | 1.38 s | 1.60 s |

Against strong RAG, only Ordinal was right on 213 questions and only RAG was right on 63 (McNemar exact p < 0.001). Seven Ordinal questions hit an API rate limit in the first run and were asked again once; four came back right. Counting them as wrong gives 78.4%. Time is from a separate run of the 147 development questions, all systems on one Railway machine, one question at a time. Ordinal is slightly slower and costs slightly more.

**This is a subset run.** The graph covers 303 of the 609 articles (listed in `data/subset_303.txt`), all systems searched those same articles, and the scored questions are those whose gold evidence lies inside them, plus questions with no answer. It is not comparable with published full-corpus numbers.

Where it helps and where it doesn't:

- The gain is in questions about order and comparison. On who/which questions the gap is small, and on questions with no answer it is level.
- `vector_rag_diverse` is the same hybrid RAG limited to one passage per article. That one rule makes RAG much stronger, so it is the baseline that counts.

Full report: [`results/REPORT_test_subset303.md`](results/REPORT_test_subset303.md). Every answer, with tokens, cost and latency: `results/*.jsonl`.

## How it works

```
(Publisher) <-PUBLISHED_BY {date}- (Article) -MENTIONS-> (Entity) -extracted relation-> (Entity)
```

1. **Build:** `bench/build_graph.py` handles each article in two steps.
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

Development used only a fixed dev slice (seed 7; 147 of its 200 questions are covered by the subset). The method was frozen in [`docs/DECISIONS.md`](docs/DECISIONS.md) before any test question was run. Headline numbers come from the other 1,650 covered questions. Scores are reported two ways:

- **Exact match** (strict).
- **Official metric**: the MultiHop-RAG repository's `qa_evaluate.py` rule, which accepts any shared token.

## Reproduce

Requirements: Linux, macOS or WSL; Docker; [uv](https://docs.astral.sh/uv/); `make`; an Anthropic API key.

```bash
cp .env.example .env              # set LLM_API_KEY; the model and its prices are filled in
make eval                         # reruns every number above -> results/REPORT_test_rerun.md
make eval-609                     # all 609 articles, extraction included -> results/REPORT_test.md
make dev                          # the dev slice only
```

`make eval` runs these steps:

1. Downloads the dataset pinned to Hugging Face revision `71ac0d0b…` and verifies its checksums.
2. Starts HydraDB 0.5.0 from the official image.
3. Loads the 303-article graph from the cached extractions, with no model calls.
4. Runs all three systems on the 1,650 test questions, then on the development questions one at a time for latency.
5. Writes the report.

It needs one Anthropic API key and costs about $2.30 in model calls. Expect roughly an hour: about 10 minutes to load the graph, and the rest depends on your rate limit. Results go to new `*_rerun*` files, so the committed answers are never reused. If it stops, run it again and it continues. Model answers can vary a little between runs.

Every per-question output, with tokens, cost and latency, is written to `results/*.jsonl`.

## Run the app

```bash
uv run uvicorn app.server:app --port 8000
```

The app has three pages:

- **Ask:** an answer and its sources ranked 1st, 2nd, 3rd by publication date, next to vector RAG's answer. Every article in the corpus is a dot on its publication day; the ones used light up.
- **Benchmark:** the results from `results/` (`node scripts/site_data.mjs` refreshes the page's data).
- **How it works:** the method and its limits.

## Environment variables

See `.env.example`. These are key names only; never commit `.env`.

## Limitations

- The corpus is fixed: 303 of the 609 MultiHop-RAG articles, news from Sep–Dec 2023. The app does not yet ingest new documents.
- An outlet and date filter could also be built on document metadata; the result credits the whole method, not graph storage alone.
- Extraction quality bounds the graph. A missed entity means a missed anchor.
- Results are for one model, Claude Haiku 5.5.
- HydraDB is run as a single local node. The benchmark does not test HydraDB at scale.

## Deployment

- **Railway** runs the `Dockerfile`: HydraDB 0.5.0, the API and the site in one container. The graph is rebuilt from cached extractions on every boot, which takes about 10 minutes and makes no model calls.
- **Vercel** serves `app/static` and proxies `/api` to Railway (`vercel.json`).

## Credits and licences

- **This repository:** MIT.
- **MultiHop-RAG:** Yixuan Tang and Yi Yang (2024), dataset licence ODC-BY.
- **HydraDB:** Elastic License 2.0. **SelfGraph:** see its repository.
- **Font:** Schibsted Grotesk (SIL Open Font License), served by Google Fonts.
